"""Tek sayfanın iyileştirilmesi: ölçüm, eğiklik, kenarlar, filtreler ve
sonucun sayfaya yazılması. Önizleme ve gerçek çıktı aynı yolu kullanır."""

from dataclasses import dataclass, replace

import cv2
import numpy as np
import pikepdf
from pikepdf import Array, Dictionary, Name

from pdf_reme.application.enhancement.analysis import (
    is_too_coarse,
    recommended_adjustments,
)
from pdf_reme.application.enhancement.options import (
    DeskewMode,
    EdgeMode,
    ScanEnhancementOptions,
)
from pdf_reme.application.enhancement.result import (
    PageResult,
    PageTreatment,
)
from pdf_reme.infrastructure.pdf.enhancement.image_encoder import (
    encode_image,
)
from pdf_reme.infrastructure.pdf.enhancement.image_filters import (
    FilteredImage,
    apply_adjustments,
)
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import (
    PageLayout,
    draw_canvas,
    inspect_page,
    largest_difference,
    render_first_page,
    single_page,
)
from pdf_reme.infrastructure.pdf.enhancement.page_content import (
    RewrittenContent,
    rewrite_content,
    unused_name,
)
from pdf_reme.infrastructure.pdf.enhancement.page_geometry import (
    PageFrame,
    Rect,
    bounds,
    matrix,
    operands,
    rotation,
    scaling,
    transform_points,
    translation,
)
from pdf_reme.infrastructure.pdf.enhancement.scan_analyzer import (
    ScanMeasurements,
    measure_scan,
)

# Otomatik düzeltmede sayfa bundan çok küçülecekse düzeltme yapılmaz.
_MIN_AUTO_SCALE = 0.85
# Kırpılan sayfada içeriğin çevresinde kalan boşluk: 5 mm.
_CROP_MARGIN_POINTS = 14.2
# Kırpma sayfayı en az bu kadar küçültmüyorsa yapılmaz.
_MAX_CROP_RATIO = 0.97
# İyileştirilen görüntünün, çıktı doğrulamasına yetecek küçük kopyası.
THUMBNAIL_DPI = 12
# Görüntü ile üstünde kalanların ayrılması, yaklaşık 72 DPI'da ve bu
# kenarlı karelerin ortalama parlaklığıyla denetlenir.
_LOOK_PIXELS = 1_500_000
_LOOK_BLOCK = 8
_MAX_LOOK_DIFFERENCE = 24

# Annotation'ın sayfa koordinatı taşıyan nokta listeleri.
_POINT_KEYS = ("/QuadPoints", "/L", "/Vertices", "/CL")


@dataclass(frozen=True)
class PreparedPage:
    """Seçeneklerden bağımsız, yeniden kullanılabilir sayfa ölçümü."""

    layout: PageLayout
    pixels: np.ndarray
    measured: ScanMeasurements


@dataclass(frozen=True)
class EnhancedPage:
    result: PageResult
    # Yazılan görüntünün kodlanmış boyutu.
    size_bytes: int
    # Sayfanın görünmesi gereken hâli, gri; üzerinde ayrıca metin veya
    # çizim kalan sayfada None.
    thumbnail: np.ndarray | None


@dataclass(frozen=True)
class _Geometry:
    """Ekran uzayında, sayfanın merkezi çevresinde düzeltme."""

    angle: float
    scale: float
    matrix: np.ndarray

    @property
    def is_identity(self) -> bool:
        return self.angle == 0


_UNCHANGED = _Geometry(0.0, 1.0, np.identity(3))


def prepare_page(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    allow_raster: bool,
) -> PreparedPage:
    layout = inspect_page(pdf, page, allow_raster)
    pixels = draw_canvas(pdf, page, layout)

    if layout.has_overlay and not _keeps_look(pdf, page, layout):
        # Metin ve çizimler görüntünün üstüne ayrılamıyor.
        layout = inspect_page(pdf, page, allow_raster, allow_overlay=False)
        pixels = draw_canvas(pdf, page, layout)

    return PreparedPage(
        layout, pixels, measure_scan(pixels, layout.dpi, layout.is_bilevel)
    )


def _keeps_look(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    layout: PageLayout,
) -> bool:
    """Görüntüye girecekler alta, kalanlar üste alınınca sayfa aynı mı
    görünür? İki çizimde de özgün görseller kullanılır: çizici görseli tam
    piksele oturttuğundan yeni bir görüntü birkaç onda bir punto kayar."""
    frame = layout.frame
    scale = min(1.0, (_LOOK_PIXELS / (frame.width * frame.height)) ** 0.5)
    size = (
        max(1, round(frame.width * scale)),
        max(1, round(frame.height * scale)),
    )

    with single_page(pdf, page) as single:
        copy = single.pages[0]
        before = render_first_page(single, size)
        layers = Dictionary(
            {
                name: _as_form(single, copy, rewrite_content(single, copy, keep))
                for name, keep in (
                    ("/Picture", layout.in_picture),
                    ("/Overlay", layout.in_overlay),
                )
            }
        )
        copy.obj["/Resources"] = Dictionary(XObject=layers)
        copy.obj["/Contents"] = single.make_stream(b"/Picture Do /Overlay Do")
        after = render_first_page(single, size)

    difference = largest_difference(
        cv2.cvtColor(before, cv2.COLOR_RGB2GRAY),
        cv2.cvtColor(after, cv2.COLOR_RGB2GRAY),
        _LOOK_BLOCK,
    )

    return difference <= _MAX_LOOK_DIFFERENCE


def _as_form(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    content: RewrittenContent,
) -> pikepdf.Stream:
    return pdf.make_stream(
        content.data,
        Type=Name.XObject,
        Subtype=Name.Form,
        BBox=page.mediabox,
        Resources=content.resources,
    )


def shrink_prepared(prepared: PreparedPage, max_pixels: int) -> PreparedPage:
    """Önizleme için küçük kopya. Ölçümler görüntüye oranlı olduğundan
    geçerli kalır; siyah-beyaz tarama ara ton oluşmasın diye küçülmez."""
    layout = prepared.layout
    ratio = (max_pixels / (layout.width * layout.height)) ** 0.5

    if ratio >= 1 or layout.is_bilevel:
        return prepared

    width = max(1, round(layout.width * ratio))
    height = max(1, round(layout.height * ratio))

    return replace(
        prepared,
        layout=replace(
            layout,
            to_pixels=layout.to_pixels
            @ scaling(width / layout.width, height / layout.height),
            width=width,
            height=height,
        ),
        pixels=cv2.resize(
            prepared.pixels, (width, height), interpolation=cv2.INTER_AREA
        ),
    )


def enhance_page(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    page_number: int,
    prepared: PreparedPage,
    options: ScanEnhancementOptions,
) -> EnhancedPage:
    """Sayfayı yerinde değiştirir. Hata olursa sayfa değişmemiş kalır:
    bütün değerler hesaplandıktan sonra yazılır."""
    layout, measured = prepared.layout, prepared.measured
    adjustments = options.adjustments or recommended_adjustments(
        measured.summary
    )
    clean_edges = options.edges != EdgeMode.KEEP
    geometry = _page_geometry(layout, measured, options)
    pixels = prepared.pixels

    if not geometry.is_identity:
        pixels, measured = _transform_scan(
            prepared, _to_array(geometry.matrix, layout), clean_edges
        )

    image = apply_adjustments(
        pixels, measured, adjustments, layout.dpi, clean_edges
    )
    moved = _moved_annotations(page, layout.frame, geometry)
    crop = (
        _crop_rect(layout, measured, moved)
        if options.edges == EdgeMode.CROP and not layout.has_overlay
        else None
    )
    content = rewrite_content(pdf, page, layout.in_overlay)
    stream = encode_image(pdf, image, layout.source_quality)
    size_bytes = len(stream.read_raw_bytes())
    _write_page(pdf, page, layout, geometry, content, stream)

    for annotation, values in moved:
        for key, value in values.items():
            annotation[key] = Array(value)

    if crop is not None:
        page.obj["/CropBox"] = Array(
            _numbers(crop.transform(layout.frame.to_user))
        )

    return EnhancedPage(
        PageResult(
            page_number,
            layout.treatment,
            angle=geometry.angle,
            cropped=crop is not None,
            scale=round(geometry.scale, 4),
            adjustments=adjustments,
            is_coarse=is_too_coarse(measured.summary, adjustments),
        ),
        size_bytes,
        None if layout.has_overlay else _thumbnail(image, layout, crop),
    )


def _page_geometry(
    layout: PageLayout,
    measured: ScanMeasurements,
    options: ScanEnhancementOptions,
) -> _Geometry:
    if options.deskew == DeskewMode.MANUAL:
        angle, smallest = options.angle, 0.0
    elif (
        options.deskew == DeskewMode.AUTO
        and not layout.has_overlay
        and layout.treatment != PageTreatment.RASTER
    ):
        angle, smallest = measured.summary.skew_correction, _MIN_AUTO_SCALE
    else:
        angle, smallest = 0.0, 0.0

    if not angle:
        return _UNCHANGED

    frame = layout.frame
    center = (frame.width / 2, frame.height / 2)
    scale = 1.0

    if measured.content is not None:
        # Dönen içerik sayfadan taşacaksa sığana kadar küçülür.
        turned = transform_points(
            rotation(angle, 1.0, center), _content_points(layout, measured)
        )
        reach = np.abs(turned - center).max(axis=0)
        scale = min(
            1.0,
            center[0] / max(reach[0], 1e-6),
            center[1] / max(reach[1], 1e-6),
        )

    if scale < smallest:
        return _UNCHANGED

    return _Geometry(angle, scale, rotation(angle, scale, center))


def _content_points(
    layout: PageLayout,
    measured: ScanMeasurements,
) -> np.ndarray:
    """İçeriği saran çokgenin ekran uzayındaki köşeleri."""
    points = measured.content * (layout.width, layout.height)
    points[:, 1] = layout.height - points[:, 1]

    return transform_points(np.linalg.inv(layout.to_pixels), points)


def _to_array(display: np.ndarray, layout: PageLayout) -> np.ndarray:
    """Ekran uzayındaki dönüşümün, satırları aşağı doğru artan piksel
    dizisindeki karşılığı."""
    flip = matrix((1, 0, 0, -1, 0, layout.height))
    to_pixels = layout.to_pixels

    return flip @ np.linalg.inv(to_pixels) @ display @ to_pixels @ flip


def _transform_scan(
    prepared: PreparedPage,
    moved: np.ndarray,
    clean_edges: bool,
) -> tuple[np.ndarray, ScanMeasurements]:
    pixels, measured = prepared.pixels, prepared.measured
    channels = measured.paper.reshape(-1, measured.paper.shape[2])
    paper = np.median(channels, axis=0)
    fill = tuple(float(value) for value in paper * 255)
    edges = measured.edges

    if clean_edges and edges.any():
        # Koyu kenar sayfayla dönmesin: yerine kâğıt gelir.
        mask = (
            cv2.resize(
                edges, pixels.shape[1::-1], interpolation=cv2.INTER_LINEAR
            )
            > 0.3
        )
        pixels = pixels.copy()
        pixels[mask] = fill if pixels.ndim == 3 else np.mean(fill)
        edges = np.zeros_like(edges)

    pixels = _warp(pixels, moved, cv2.INTER_CUBIC, fill)

    if prepared.layout.is_bilevel:
        pixels = np.where(pixels < 128, np.uint8(0), np.uint8(255))

    def warp_map(values: np.ndarray, border) -> np.ndarray:
        rows, columns = values.shape[:2]
        shrink = scaling(
            columns / prepared.layout.width, rows / prepared.layout.height
        )
        local = np.linalg.inv(shrink) @ moved @ shrink

        return _warp(values, local, cv2.INTER_LINEAR, border).reshape(
            values.shape
        )

    content = measured.content

    if content is not None:
        size = (prepared.layout.width, prepared.layout.height)
        content = np.clip(
            transform_points(moved, content * size) / size, 0, 1
        )

    return pixels, replace(
        measured,
        paper=warp_map(measured.paper, tuple(map(float, paper))),
        picture=warp_map(measured.picture, 0),
        edges=warp_map(edges, 0),
        content=content,
    )


def _warp(values: np.ndarray, moved: np.ndarray, method: int, border):
    # OpenCV'de tam sayı koordinat pikselin köşesi değil, merkezidir.
    centered = translation(0.5, 0.5) @ moved @ translation(-0.5, -0.5)

    return cv2.warpAffine(
        values,
        centered.T[:2],
        values.shape[1::-1],
        flags=method,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=border,
    )


def _crop_rect(
    layout: PageLayout,
    measured: ScanMeasurements,
    moved: list[tuple[Dictionary, dict]],
) -> Rect | None:
    """İçeriği ve annotation'ları boşluğuyla saran alan, ekran uzayında."""
    if measured.content is None:
        return None

    frame = layout.frame
    points = [_content_points(layout, measured)]

    for annotation, values in moved:
        rect = values.get("/Rect") or [float(v) for v in annotation["/Rect"]]
        points.append(transform_points(frame.to_display, rect))

    content = bounds(np.concatenate(points))
    crop = Rect(
        content.left - _CROP_MARGIN_POINTS,
        content.bottom - _CROP_MARGIN_POINTS,
        content.right + _CROP_MARGIN_POINTS,
        content.top + _CROP_MARGIN_POINTS,
    ).intersect(frame.rect)

    if not 0 < crop.area < frame.rect.area * _MAX_CROP_RATIO:
        return None

    return crop


def separate_annotations(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    seen: set[tuple[int, int]],
) -> None:
    """Önceki sayfalarla (`seen`) paylaşılan bağlantı ve notları kopyalar:
    her sayfanınki kendi taramasıyla taşınmalıdır."""
    annotations = page.obj.get("/Annots")

    if not isinstance(annotations, Array):
        return

    is_shared = annotations.is_indirect and annotations.objgen in seen
    is_changed = is_shared
    own = []
    used = {annotations.objgen} if annotations.is_indirect else set()

    for annotation in annotations:
        if isinstance(annotation, Dictionary):
            if annotation.is_indirect:
                is_copied = annotation.objgen in seen
                used.add(annotation.objgen)
            else:
                is_copied = is_shared

            if is_copied:
                annotation = pdf.make_indirect(Dictionary(annotation))
                is_changed = True

                if "/P" in annotation:
                    annotation["/P"] = page.obj

        own.append(annotation)

    if is_changed:
        page.obj["/Annots"] = Array(own)

    seen |= used


def _moved_annotations(
    page: pikepdf.Page,
    frame: PageFrame,
    geometry: _Geometry,
) -> list[tuple[Dictionary, dict[str, list[float]]]]:
    """Bağlantı, form alanı ve notlar ile alacakları değerler: hepsi,
    altlarındaki tarama ile taşınır."""
    annotations = [
        annotation
        for annotation in page.obj.get("/Annots", [])
        if isinstance(annotation, Dictionary) and "/Rect" in annotation
    ]

    if geometry.is_identity:
        return [(annotation, {}) for annotation in annotations]

    user = _in_user_space(geometry, frame)
    moved = []

    for annotation in annotations:
        rect = bounds(
            np.reshape([float(v) for v in annotation["/Rect"]], (2, 2))
        )
        # Kutu eksenlere paralel kalır: merkezi taşınır, dönmez.
        center = transform_points(
            user,
            [((rect.left + rect.right) / 2, (rect.bottom + rect.top) / 2)],
        )[0]
        half = np.array((rect.width, rect.height)) / 2 * geometry.scale
        values = {
            "/Rect": _rounded(np.concatenate((center - half, center + half)))
        }

        for key in _POINT_KEYS:
            if key in annotation:
                values[key] = _moved_points(user, annotation[key])

        if "/InkList" in annotation:
            values["/InkList"] = [
                Array(_moved_points(user, stroke))
                for stroke in annotation["/InkList"]
            ]

        moved.append((annotation, values))

    return moved


def _in_user_space(geometry: _Geometry, frame: PageFrame) -> np.ndarray:
    return frame.to_display @ geometry.matrix @ frame.to_user


def _moved_points(user: np.ndarray, values) -> list[float]:
    numbers = [float(value) for value in values]

    return _rounded(transform_points(user, numbers).ravel())


def _rounded(values) -> list[float]:
    return [round(float(value), 4) for value in values]


def _numbers(rect: Rect) -> list[float]:
    return _rounded((rect.left, rect.bottom, rect.right, rect.top))


def _write_page(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    layout: PageLayout,
    geometry: _Geometry,
    content,
    stream: pikepdf.Stream,
) -> None:
    resources = content.resources
    images = resources.get("/XObject", Dictionary())
    name = unused_name(images.keys(), "/PdfRemeScan")
    images[name] = pdf.make_indirect(stream)
    resources["/XObject"] = images
    data = b"q %s cm %s Do Q\nq %s cm\n%s\nQ" % (
        _matrix_text(layout.placement),
        name.encode(),
        _matrix_text(_in_user_space(geometry, layout.frame)),
        content.data,
    )
    contents = pdf.make_stream(data)
    page.obj["/Resources"] = resources
    page.obj["/Contents"] = contents

    # Eski görüntünün küçük resmi artık sayfayı göstermez.
    if Name.Thumb in page.obj:
        del page.obj[Name.Thumb]


def _matrix_text(value: np.ndarray) -> bytes:
    return " ".join(f"{item:.6f}" for item in operands(value)).encode()


def _thumbnail(
    image: FilteredImage,
    layout: PageLayout,
    crop: Rect | None,
) -> np.ndarray:
    pixels = image.pixels

    if pixels.ndim == 3:
        pixels = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)

    area = (crop or layout.frame.rect).transform(layout.to_pixels)
    top = max(0, round(layout.height - area.top))
    bottom = max(top + 1, round(layout.height - area.bottom))
    left = max(0, round(area.left))
    right = max(left + 1, round(area.right))
    horizontal, vertical = layout.dpi

    return cv2.resize(
        pixels[top:bottom, left:right],
        (
            max(1, round((right - left) * THUMBNAIL_DPI / horizontal)),
            max(1, round((bottom - top) * THUMBNAIL_DPI / vertical)),
        ),
        interpolation=cv2.INTER_AREA,
    )
