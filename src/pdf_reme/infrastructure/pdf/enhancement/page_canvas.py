"""Sayfanın tarama katmanının bulunması ve kendi pikselleriyle, yeniden
örneklenmeden çizilmesi."""

import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO

import cv2
import numpy as np
import pikepdf
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize
from PySide6.QtGui import QImage
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.enhancement.result import (
    PageTreatment,
    SkipReason,
)
from pdf_reme.application.pdf_analysis import ImageEncoding
from pdf_reme.infrastructure.pdf.drawable_images import is_data_drawable
from pdf_reme.infrastructure.pdf.enhancement.image_encoder import (
    SourceCoding,
)
from pdf_reme.infrastructure.pdf.enhancement.page_content import (
    Mark,
    MarkKind,
    read_marks,
    rewrite_content,
)
from pdf_reme.infrastructure.pdf.enhancement.page_geometry import (
    UNIT_SQUARE,
    PageFrame,
    Rect,
    operands,
    scaling,
    translation,
)
from pdf_reme.infrastructure.pdf.page_drawing import draw_page
from pdf_reme.infrastructure.pdf.pdf_image_support import inspect_image

POINTS_PER_INCH = 72
RASTER_DPI = 300
MAX_DPI = 1200
# Renkli sayfada tepe bellek bunun yaklaşık otuz katı bayttır.
MAX_CANVAS_PIXELS = 60_000_000
# Bu kadarını kaplayan görsel, altında kalan her şeyi örter.
_COVERING_RATIO = 0.95
# Görselin kenarından bu kadar (punto) taşan çizim örtülmüş sayılır.
_HIDDEN_MARGIN = 1
# Tarama sayılmak için görsellerin sayfada kaplaması gereken alan.
_MIN_SCAN_RATIO = 0.1
# Üzerinde görünür metin veya çizim de varsa beklenen alan.
_MIN_MIXED_SCAN_RATIO = 0.5
# Damga, sayfa numarası, antet; ötesi dijital belgedir.
_MAX_OVERLAY_TEXT = 300
_MAX_OVERLAY_VECTORS = 100
# Çözünürlüğü belirleyen görselin en az kaplaması gereken alan.
_MIN_GRID_RATIO = 0.2
# Bu çözünürlüğün altındaki taramada, sayfanın en az bu kadarını kaplayan
# daha ince bir görsel en çok bu kat küçülebilir.
_FINE_DPI = 195
_MIN_DETAIL_RATIO = 0.002
_MAX_DETAIL_LOSS = 2
# Harfleri taşıyan maske, altındaki kaba zeminden en az bu kat incedir;
# damga ve logolar taramanın çözünürlüğünü değiştirmez.
_MIN_MASK_DETAIL = 1.5
# Görselin çözülebildiğinin denendiği sayfanın kenarı.
_PROBE_SIDE = 32
_TRANSPARENCY_KEYS = (
    "/ImageMask",
    "/SMask",
    "/Mask",
    "/SMaskInData",
    "/OC",
)
# Piksel başına bundan az bit, belirgin kayıplı JPEG 2000 demektir.
_LOSSY_JPX_BITS = 1


class PageSkipped(Exception):
    """Sayfa güvenle işlenemez; olduğu gibi bırakılır."""

    def __init__(self, reason: SkipReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True)
class PageLayout:
    """Sayfanın hangi çizimlerinin görüntüye alınacağı ve ızgarası."""

    frame: PageFrame
    treatment: PageTreatment
    # Görüntünün üstünde kalan metin ve çizimlerin sırası.
    overlay: frozenset[int]
    # Görüntüye görsellerden başka, örtülmemiş çizim de girer.
    has_shapes: bool
    # Görüntüde tek görselden başka hiçbir çizim yoktur.
    is_single_image: bool
    is_bilevel: bool
    # Ekran uzayından (punto) piksele, y yukarı.
    to_pixels: np.ndarray
    width: int
    height: int
    source_coding: SourceCoding
    # Sayfada yer kaplayan görseller ve ekran uzayındaki alanları.
    images: tuple[tuple[Mark, Rect], ...] = ()
    # Taramanın arkasında kaldığı varsayılıp hiç çizilmeyenler.
    dropped: frozenset[int] = frozenset()

    @property
    def has_overlay(self) -> bool:
        return bool(self.overlay)

    @property
    def needs_check(self) -> bool:
        """Sayfanın görünümü değişmiş olabilir mi?"""
        return bool(self.overlay or self.dropped)

    @property
    def dpi(self) -> tuple[float, float]:
        """Yatay ve dikey; faks taramalarında farklıdırlar."""
        unit = POINTS_PER_INCH / self.frame.user_unit

        return self.to_pixels[0, 0] * unit, self.to_pixels[1, 1] * unit

    @property
    def placement(self) -> np.ndarray:
        """Birim kareyi sayfada görüntünün yerine taşır."""
        return (
            scaling(self.width, self.height)
            @ np.linalg.inv(self.to_pixels)
            @ self.frame.to_user
        )

    def in_picture(self, mark: Mark) -> bool:
        return (
            mark.order not in self.overlay and mark.order not in self.dropped
        )

    def in_overlay(self, mark: Mark) -> bool:
        return mark.order in self.overlay


def page_layouts(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    allow_raster: bool,
) -> Iterator[PageLayout]:
    """Sayfanın görüntü ve üstünde kalanlar olarak ayrılabileceği biçimler,
    tercih sırasıyla. `needs_check` olan biçim, yalnızca sayfanın görünümünü
    koruyorsa kullanılmalıdır."""
    frame = PageFrame.of(page)
    marks = read_marks(pdf, page)
    images = [
        (mark, _coverage(mark, frame))
        for mark in marks
        if mark.kind == MarkKind.IMAGE
    ]
    covering = next(
        (
            mark
            for mark, ratio in reversed(images)
            if mark.is_solid and ratio >= _COVERING_RATIO
        ),
        None,
    )
    shown = [
        mark
        for mark in marks
        if mark.kind != MarkKind.IMAGE
        and mark.visible
        and not _is_covered(mark, covering, frame)
    ]
    drawn = [
        mark
        for mark in shown
        if covering is None or mark.order > covering.order
    ]
    grid = _grid_image(images, frame)
    treatment = _scan_treatment(images, drawn, grid, frame)

    if treatment is not None:
        is_coarse = _is_coarse(grid, frame)

        # Taramanın kenarından görünebilecekler, çoğu kez görünmeyen OCR
        # metnidir.
        for rest in (drawn, shown) if len(drawn) < len(shown) else (shown,):
            for under in _separations(rest, drawn, images, is_coarse):
                yield _layout(
                    frame, marks, images, rest, under, grid, treatment, shown
                )

    if not allow_raster:
        raise PageSkipped(SkipReason.NO_SCAN)

    if grid is not None and _coverage(grid, frame) < _MIN_SCAN_RATIO:
        # Küçük bir logonun çözünürlüğü bütün sayfaya uygulanmaz.
        grid = None

    yield _layout(
        frame, marks, images, shown, shown, grid, PageTreatment.RASTER, shown
    )


def _layout(
    frame: PageFrame,
    marks: list[Mark],
    images: list[tuple[Mark, float]],
    kept: list[Mark],
    under: list[Mark],
    grid: Mark | None,
    treatment: PageTreatment,
    shown: list[Mark],
) -> PageLayout:
    """`shown`: görünebilecek metin ve çizimler; `kept`: bunlardan
    çizilenler; `under`: çizilenlerden görüntüye alınanlar."""
    is_raster = treatment == PageTreatment.RASTER
    overlay = _orders(kept) - _orders(under)
    dropped = _orders(shown) - _orders(kept)
    left_out = overlay | dropped
    pictured = [
        mark for mark in marks if mark.visible and mark.order not in left_out
    ]
    to_pixels = _pixel_grid(frame, grid, is_raster)
    canvas = frame.rect.transform(to_pixels)
    # Tam piksele yuvarlanan alan görünen sayfadan küçük olamaz.
    left, bottom = _floor(canvas.left), _floor(canvas.bottom)
    width = _ceil(canvas.right) - left
    height = _ceil(canvas.top) - bottom

    if width * height > MAX_CANVAS_PIXELS:
        raise PageSkipped(SkipReason.TOO_LARGE)

    return PageLayout(
        frame=frame,
        treatment=treatment,
        overlay=overlay,
        has_shapes=is_raster
        or bool(under)
        or any(mark.is_patterned for mark, _ in images),
        is_single_image=len(pictured) == 1 and len(images) == 1,
        is_bilevel=not is_raster
        and all(mark.is_bilevel for mark, _ in images)
        and all(mark.is_bilevel for mark in under),
        to_pixels=to_pixels @ translation(-left, -bottom),
        width=width,
        height=height,
        source_coding=_source_coding(images, grid),
        images=tuple(
            (mark, UNIT_SQUARE.transform(mark.ctm @ frame.to_display))
            for mark, ratio in images
            if ratio
        ),
        dropped=dropped,
    )


def _orders(marks: list[Mark]) -> frozenset[int]:
    return frozenset(mark.order for mark in marks)


def _is_covered(
    mark: Mark,
    covering: Mark | None,
    frame: PageFrame,
) -> bool:
    """Sonradan çizilen görselin altında bütünüyle kalıyor mu? Metnin yeri
    bilinmez; sayfanın her yerinde olabilir."""
    if covering is None or mark.order > covering.order:
        return False

    area, cover = mark.bounds.intersect(frame.visible), covering.bounds

    return (
        area.left >= cover.left - _HIDDEN_MARGIN
        and area.bottom >= cover.bottom - _HIDDEN_MARGIN
        and area.right <= cover.right + _HIDDEN_MARGIN
        and area.top <= cover.top + _HIDDEN_MARGIN
    )


def _scan_treatment(
    images: list[tuple[Mark, float]],
    drawn: list[Mark],
    grid: Mark | None,
    frame: PageFrame,
) -> PageTreatment | None:
    """Taranmış sayfa değilse None."""
    if any(mark.is_hidden for mark, _ in images) or _loses_detail(
        images, grid, frame
    ):
        return None

    scanned = min(1.0, sum(ratio for _, ratio in images))

    if not drawn and scanned >= _MIN_SCAN_RATIO:
        return (
            PageTreatment.IMAGE
            if len(images) == 1
            else PageTreatment.COMPOSITE
        )

    if scanned >= _MIN_MIXED_SCAN_RATIO and _is_light(drawn):
        return PageTreatment.IMAGE

    return None


def _separations(
    shown: list[Mark],
    drawn: list[Mark],
    images: list[tuple[Mark, float]],
    is_coarse: bool,
) -> list[list[Mark]]:
    """Görüntüye alınabilecek çizimler, tercih sırasıyla. Zemin kutuları
    görüntüye aittir; başka çizimler, üstte kalabiliyorsa üstte kalır."""
    under = _drawn_under_images(shown, drawn, images)
    has_only_boxes = all(mark.is_box for mark in under)
    found = []

    if has_only_boxes or not is_coarse:
        found.append(under)

    if under and _is_light(shown):
        found.insert(1 if has_only_boxes else 0, [])

    return found


def _drawn_under_images(
    shown: list[Mark],
    drawn: list[Mark],
    images: list[tuple[Mark, float]],
) -> list[Mark]:
    """Üstte bırakılırsa görüntüye alınan bir çizimi örtebilecek olanlar."""
    first = drawn[0].order if drawn else math.inf
    # Sayfayı örten görselden önce çizilip kenarından görünenler.
    under = [
        mark for mark in shown if mark.order < first and not mark.is_hidden
    ]
    above = [mark for mark, ratio in images if ratio and mark.order > first]

    # Sondan başa: görüntüye alınan çizim, altındakini de götürür.
    for mark in reversed(drawn):
        if (
            mark.kind == MarkKind.VECTOR
            and not mark.is_hidden
            and any(
                other.order > mark.order
                and _overlap(mark.bounds, other.bounds)
                for other in above
            )
        ):
            under.append(mark)
            above.append(mark)

    return under


def _overlap(first: Rect, second: Rect) -> bool:
    shared = first.intersect(second)

    # Yatay veya dikey çizginin alanı yoktur.
    return shared.width >= 0 and shared.height >= 0


def draw_canvas(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    layout: PageLayout,
) -> np.ndarray:
    """Görüntüye alınan çizimler: gri (y, x) veya RGB (y, x, 3)."""
    if not layout.is_single_image:
        # Çözülemeyen görselin yeri, altındaki çizimle dolu görünür.
        _require_decodable([mark.image for mark, _ in layout.images])

    size = layout.width, layout.height

    with single_page(pdf, page) as single:
        copy = single.pages[0]
        content = rewrite_content(single, copy, layout.in_picture)
        view = layout.frame.to_display @ layout.to_pixels
        data = content.data

        for key in list(copy.obj.keys()):
            if key != "/Type" and key != "/Parent":
                del copy.obj[key]

        if layout.has_shapes:
            # Desenler `cm` ile ölçeklenmez; sayfa kutusu büyütülür.
            box = Rect(0, 0, *size).transform(np.linalg.inv(view))
            copy.obj["/Rotate"] = page.rotation
        else:
            box = Rect(0, 0, *size)
            data = b"q %s cm\n%s\nQ" % (
                " ".join(f"{value:.6f}" for value in operands(view)).encode(),
                data,
            )

        copy.obj["/MediaBox"] = pikepdf.Array(
            [round(v, 6) for v in (box.left, box.bottom, box.right, box.top)]
        )
        copy.obj["/Resources"] = content.resources
        copy.obj["/Contents"] = single.make_stream(data)
        image = _draw_pdf(_saved(single), size)

    _require_drawn(image, layout)
    pixels = image_pixels(image)

    if layout.is_bilevel:
        # Eğik yerleştirilmiş tarama çizilirken ara tonlar oluşur.
        return np.where(pixels[..., 1] < 128, np.uint8(0), np.uint8(255))

    return _drop_gray_channels(pixels)


def _require_drawn(image: QImage, layout: PageLayout) -> None:
    """Çözülemeyen görsel hata vermez, yeri boş kalır: böyle bir sayfa
    boş görüntüyle değiştirilmemelidir."""
    rgba = _rgba(image)

    for mark, area in layout.images:
        if not mark.is_opaque or mark.is_hidden:
            continue

        box = area.transform(layout.to_pixels)
        left, right = max(0, _floor(box.left)), max(1, _ceil(box.right))
        top = max(0, layout.height - _ceil(box.top))
        bottom = max(1, layout.height - _floor(box.bottom))
        drawn = rgba[top:bottom, left:right, 3]

        if drawn.size and not drawn.any():
            raise PageSkipped(SkipReason.UNREADABLE)


def _require_decodable(images: list[pikepdf.Stream | None]) -> None:
    """Her görsel ve maskesi, kendi başına boş bir sayfaya çizilir."""
    found: dict[tuple[int, int], pikepdf.Stream] = {}

    for image in images:
        if image is None:
            continue

        for item in (image, image.get("/SMask"), image.get("/Mask")):
            if isinstance(item, pikepdf.Stream):
                found[item.objgen] = item

    if not found:
        return

    with pikepdf.new() as sheet:
        for image in found.values():
            copy = sheet.copy_foreign(image)

            if copy.get("/ImageMask", False):
                copy["/ColorSpace"] = pikepdf.Name.DeviceGray

            for key in _TRANSPARENCY_KEYS:
                if key in copy:
                    del copy[key]

            page = sheet.add_blank_page(page_size=(_PROBE_SIDE, _PROBE_SIDE))
            page.obj["/Resources"] = pikepdf.Dictionary(
                XObject=pikepdf.Dictionary(Probe=copy)
            )
            page.obj["/Contents"] = sheet.make_stream(
                b"%d 0 0 %d 0 0 cm /Probe Do" % (_PROBE_SIDE, _PROBE_SIDE)
            )

        data = _saved(sheet)

    side = (_PROBE_SIDE, _PROBE_SIDE)

    with _opened(data) as document:
        for index in range(len(found)):
            drawn = _draw_page(document, index, side)

            if not _rgba(drawn)[..., 3].any():
                raise PageSkipped(SkipReason.UNREADABLE)


@contextmanager
def single_page(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
) -> Iterator[pikepdf.Pdf]:
    """Yalnızca bu sayfanın kopyasını taşıyan belge."""
    with pikepdf.new() as single:
        single.pages.append(page)
        _copy_layers(pdf, single)

        yield single


def _saved(pdf: pikepdf.Pdf) -> bytes:
    buffer = BytesIO()
    pdf.save(buffer, compress_streams=False)

    return buffer.getvalue()


def _copy_layers(source: pikepdf.Pdf, target: pikepdf.Pdf) -> None:
    """Hangi katmanların gizli olduğu sayfada değil, belgede yazar."""
    layers = source.Root.get("/OCProperties")

    if layers is not None:
        target.Root["/OCProperties"] = target.copy_foreign(
            source.make_indirect(layers)
        )


def render_first_page(
    pdf: pikepdf.Pdf,
    size: tuple[int, int],
    annotations: bool = False,
) -> np.ndarray:
    """Bellekteki belgenin ilk sayfası, beyaz zeminde RGB."""
    return image_pixels(_draw_pdf(_saved(pdf), size, annotations))


def render_first_layer(
    pdf: pikepdf.Pdf,
    size: tuple[int, int],
) -> np.ndarray:
    """İlk sayfanın içeriği saydam zeminde: önceden çarpılmış RGBA."""
    image = _draw_pdf(_saved(pdf), size)

    return _rgba(image).copy()


def render_layers(
    data: bytes,
    sizes: list[tuple[int, int]],
) -> Iterator[np.ndarray]:
    """Belgenin sayfaları sırayla, saydam zeminde önceden çarpılmış RGBA.
    Her görüntü yalnızca bir sonraki istenene kadar geçerlidir."""
    with _opened(data) as document:
        for index, size in enumerate(sizes):
            image = _draw_page(document, index, size)

            yield _rgba(image)


def _draw_pdf(
    data: bytes,
    size: tuple[int, int],
    annotations: bool = False,
) -> QImage:
    with _opened(data) as document:
        return _draw_page(document, 0, size, annotations)


@contextmanager
def _opened(data: bytes) -> Iterator[QPdfDocument]:
    if not is_data_drawable(data):
        raise PageSkipped(SkipReason.UNREADABLE)

    document = QPdfDocument()
    # `source`, belge kapanana kadar yaşamalıdır.
    source = QByteArray(data)
    device = QBuffer(source)
    device.open(QIODevice.OpenModeFlag.ReadOnly)

    try:
        document.load(device)

        yield document
    finally:
        document.close()
        device.close()


def render_page(
    document: QPdfDocument,
    index: int,
    size: tuple[int, int],
    annotations: bool = False,
) -> np.ndarray:
    """Sayfanın beyaz zemindeki RGB pikselleri."""
    return image_pixels(_draw_page(document, index, size, annotations))


def _draw_page(
    document: QPdfDocument,
    index: int,
    size: tuple[int, int],
    annotations: bool = False,
) -> QImage:
    """Zemini saydam bırakılmış görüntü."""
    image = draw_page(document, index, QSize(*size), annotations)

    if image.isNull():
        raise PageSkipped(SkipReason.UNREADABLE)

    return image.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)


def _rgba(image: QImage) -> np.ndarray:
    """Kopyasız görünüm; `image` yaşadığı sürece geçerlidir."""
    width, height = image.width(), image.height()

    return np.frombuffer(image.constBits(), np.uint8).reshape(
        height, image.bytesPerLine(), 1
    )[:, : width * 4].reshape(height, width, 4)


def image_pixels(image: QImage) -> np.ndarray:
    # Önceden çarpılmış alfada beyaz zemin, eksik alfanın eklenmesidir.
    rgba = _rgba(image)
    alpha = rgba[..., 3]
    rgb = cv2.cvtColor(rgba, cv2.COLOR_RGBA2RGB)

    if alpha.min() < 255:
        rgb = cv2.add(rgb, cv2.cvtColor(255 - alpha, cv2.COLOR_GRAY2RGB))

    return rgb


def largest_difference(
    first: np.ndarray,
    second: np.ndarray,
    block: int,
) -> int:
    """İki gri görüntünün en farklı karesindeki ortalama fark. `block`:
    karenin kenarı."""
    height, width = first.shape
    blocks = cv2.resize(
        cv2.absdiff(first, second),
        (max(1, width // block), max(1, height // block)),
        interpolation=cv2.INTER_AREA,
    )

    return int(blocks.max())


def _drop_gray_channels(pixels: np.ndarray) -> np.ndarray:
    red, green, blue = cv2.split(pixels)

    if np.array_equal(red, green) and np.array_equal(green, blue):
        return red

    return pixels


def _coverage(mark: Mark, frame: PageFrame) -> float:
    drawn = mark.bounds.intersect(frame.visible)
    box = UNIT_SQUARE.transform(mark.ctm)

    if not box.area or min(drawn.width, drawn.height) <= 0:
        return 0.0

    # Eğik görselin çevreleyen kutusu kendisinden büyüktür.
    true_area = abs(np.linalg.det(mark.ctm[:2, :2]))

    return drawn.area / frame.visible.area * min(1.0, true_area / box.area)


def _is_light(overlay: list[Mark]) -> bool:
    text = sum(len(mark.text) for mark in overlay)
    vectors = sum(mark.kind == MarkKind.VECTOR for mark in overlay)

    return text <= _MAX_OVERLAY_TEXT and vectors <= _MAX_OVERLAY_VECTORS


def _grid_image(
    images: list[tuple[Mark, float]],
    frame: PageFrame,
) -> Mark | None:
    """Pikselleri korunacak görsel: sayfanın kayda değer kısmını kaplayan
    en yüksek çözünürlüklü olan. Benzer çözünürlüktekilerin alanları
    birlikte sayılır."""
    candidates = [
        (mark, ratio)
        for mark, ratio in images
        if ratio > 0 and min(mark.size) > 1
    ]

    if not candidates:
        return None

    candidates.sort(key=lambda item: _pixel_density(item[0]), reverse=True)
    covered = 0.0

    for mark, ratio in candidates:
        covered += ratio

        if covered >= _MIN_GRID_RATIO:
            break
    else:
        mark = max(candidates, key=lambda item: item[1])[0]

    if not _is_coarse(mark, frame):
        return mark

    # Katmanlı taramada harfler, az yer kaplasa da ince olan maskededir.
    finer = _pixel_density(mark) * _MIN_MASK_DETAIL**2

    return next(
        (
            layer
            for layer, ratio in candidates
            if not layer.is_opaque
            and ratio >= _MIN_DETAIL_RATIO
            and _pixel_density(layer) >= finer
        ),
        mark,
    )


def _loses_detail(
    images: list[tuple[Mark, float]],
    grid: Mark | None,
    frame: PageFrame,
) -> bool:
    """Kaba taramanın üzerindeki ince görsel, taramanın çözünürlüğüne
    inince okunmaz olur."""
    return _is_coarse(grid, frame) and any(
        _pixel_density(mark) > _pixel_density(grid) * _MAX_DETAIL_LOSS**2
        for mark, ratio in images
        if ratio >= _MIN_DETAIL_RATIO
    )


def _is_coarse(grid: Mark | None, frame: PageFrame) -> bool:
    """Bu çözünürlükte küçük yazı ve ince çizgi okunmaz olur."""
    unit = (POINTS_PER_INCH / frame.user_unit) ** 2

    return grid is not None and _pixel_density(grid) * unit < _FINE_DPI**2


def _source_coding(
    images: list[tuple[Mark, float]],
    grid: Mark | None,
) -> SourceCoding:
    if grid is None or grid.image is None:
        return SourceCoding()

    support = inspect_image(grid.image)

    if support.encoding != ImageEncoding.JPX:
        return SourceCoding(jpeg_quality=support.jpeg_quality)

    # JPEG 2000 kalitesini yazmaz; piksel başına düşen bitten anlaşılır.
    bits = 8 * len(grid.image.read_raw_bytes()) / (grid.size[0] * grid.size[1])

    # Katmanlı taramada zemin, harfleri taşıyan maskeden bağımsız ve
    # onun için yetersiz sıkıştırılmıştır.
    if bits >= _LOSSY_JPX_BITS or sum(ratio > 0 for _, ratio in images) > 1:
        return SourceCoding()

    return SourceCoding(jpx_bits=bits)


def _pixel_density(mark: Mark) -> float:
    area = abs(np.linalg.det(mark.ctm[:2, :2]))

    return mark.size[0] * mark.size[1] / area


def _pixel_grid(
    frame: PageFrame,
    image: Mark | None,
    is_raster: bool,
) -> np.ndarray:
    fallback = RASTER_DPI / POINTS_PER_INCH * frame.user_unit
    largest = MAX_DPI / POINTS_PER_INCH * frame.user_unit

    if image is None:
        return scaling(fallback, fallback)

    placed = image.ctm @ frame.to_display
    box = UNIT_SQUARE.transform(placed)
    horizontal, vertical = np.linalg.norm(placed[:2, :2], axis=1)
    width, height = image.size

    if abs(placed[0, 0]) < abs(placed[0, 1]):
        # Görsel ekranda yan duruyor.
        horizontal, vertical = vertical, horizontal
        width, height = height, width

    x, y = width / horizontal, height / vertical

    if is_raster:
        x = y = max(fallback, min(x, y))

    if max(x, y) > largest:
        return scaling(min(x, largest), min(y, largest))

    # Görselin sol alt köşesi tam piksele oturur: tarama birebir çizilir.
    return translation(-box.left, -box.bottom) @ scaling(x, y)


def _floor(value: float) -> int:
    return math.floor(value + 1e-3)


def _ceil(value: float) -> int:
    return math.ceil(value - 1e-3)
