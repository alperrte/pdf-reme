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
from PySide6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions

from pdf_reme.application.enhancement.result import (
    PageTreatment,
    SkipReason,
)
from pdf_reme.application.pdf_analysis import ImageEncoding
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
from pdf_reme.infrastructure.pdf.pdf_image_support import inspect_image

POINTS_PER_INCH = 72
RASTER_DPI = 300
MAX_DPI = 1200
# Renkli sayfada tepe bellek bunun yaklaşık otuz katı bayttır.
MAX_CANVAS_PIXELS = 60_000_000
# Bu kadarını kaplayan görsel, altında kalan her şeyi örter.
_COVERING_RATIO = 0.95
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
_FINE_DPI = 200
_MIN_DETAIL_RATIO = 0.002
_MAX_DETAIL_LOSS = 2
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
_LOSSY_JPX_QUALITY = 50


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
    # Çözünürlüğü belirleyen görsel kayıplı sıkıştırılmışsa JPEG kalitesi.
    source_quality: int | None = None
    # Sayfada yer kaplayan görseller ve ekran uzayındaki alanları.
    images: tuple[tuple[Mark, Rect], ...] = ()

    @property
    def has_overlay(self) -> bool:
        return bool(self.overlay)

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
        return mark.order not in self.overlay

    def in_overlay(self, mark: Mark) -> bool:
        return mark.order in self.overlay


def inspect_page(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    allow_raster: bool,
    allow_overlay: bool = True,
) -> PageLayout:
    """`allow_overlay` kapalıysa üzerinde metin veya çizim kalacak sayfa
    tarama sayılmaz."""
    frame = PageFrame.of(page)
    marks = read_marks(pdf, page)
    images = [
        (mark, _coverage(mark, frame))
        for mark in marks
        if mark.kind == MarkKind.IMAGE
    ]
    covering = max(
        (
            mark.order
            for mark, ratio in images
            if mark.is_solid and ratio >= _COVERING_RATIO
        ),
        default=0,
    )
    drawn = [
        mark
        for mark in marks
        if mark.kind != MarkKind.IMAGE
        and mark.visible
        and mark.order > covering
    ]
    grid = _grid_image(images)
    treatment = _scan_treatment(images, drawn, grid, frame)
    under: list[Mark] = []

    if treatment is not None:
        under = _drawn_under_images(drawn, images)

        if len(under) < len(drawn) and not allow_overlay:
            treatment = None

    if treatment is None:
        if not allow_raster:
            raise PageSkipped(SkipReason.NO_SCAN)

        treatment = PageTreatment.RASTER

    is_raster = treatment == PageTreatment.RASTER
    overlay = frozenset(mark.order for mark in drawn) - frozenset(
        mark.order for mark in (drawn if is_raster else under)
    )
    pictured = [
        mark for mark in marks if mark.visible and mark.order not in overlay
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
        has_shapes=is_raster or bool(under),
        is_single_image=len(pictured) == 1 and len(images) == 1,
        is_bilevel=not is_raster
        and all(mark.is_bilevel for mark, _ in images)
        and all(mark.is_bilevel for mark in under),
        to_pixels=to_pixels @ translation(-left, -bottom),
        width=width,
        height=height,
        source_quality=_source_quality(grid),
        images=tuple(
            (mark, UNIT_SQUARE.transform(mark.ctm @ frame.to_display))
            for mark, ratio in images
            if ratio
        ),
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


def _drawn_under_images(
    drawn: list[Mark],
    images: list[tuple[Mark, float]],
) -> list[Mark]:
    """Bir görselin altında kalan zeminler: üstte bırakılırlarsa görseli
    örterler."""
    return [
        mark
        for mark in drawn
        if mark.kind == MarkKind.VECTOR
        and not mark.is_hidden
        and any(
            image.order > mark.order
            and ratio
            and _overlap(mark.bounds, image.bounds)
            for image, ratio in images
        )
    ]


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
        if not mark.is_opaque:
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

    for index in range(len(found)):
        drawn = _draw_pdf(data, (_PROBE_SIDE, _PROBE_SIDE), index=index)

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


def _draw_pdf(
    data: bytes,
    size: tuple[int, int],
    annotations: bool = False,
    index: int = 0,
) -> QImage:
    document = QPdfDocument()
    # `source`, belge kapanana kadar yaşamalıdır.
    source = QByteArray(data)
    device = QBuffer(source)
    device.open(QIODevice.OpenModeFlag.ReadOnly)

    try:
        document.load(device)

        return _draw_page(document, index, size, annotations)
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
    annotations: bool,
) -> QImage:
    """Zemini saydam bırakılmış görüntü."""
    options = QPdfDocumentRenderOptions()

    if annotations:
        options.setRenderFlags(
            QPdfDocumentRenderOptions.RenderFlag.Annotations
        )

    image = document.render(index, QSize(*size), options)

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


def _grid_image(images: list[tuple[Mark, float]]) -> Mark | None:
    """Pikselleri korunacak görsel: sayfanın kayda değer kısmını kaplayan
    en yüksek çözünürlüklü olan (katmanlı taramada metin maskesi).
    Benzer çözünürlüktekilerin alanları birlikte sayılır."""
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
            return mark

    return max(candidates, key=lambda item: item[1])[0]


def _loses_detail(
    images: list[tuple[Mark, float]],
    grid: Mark | None,
    frame: PageFrame,
) -> bool:
    """Kaba taramanın üzerindeki ince görsel, taramanın çözünürlüğüne
    inince okunmaz olur."""
    if grid is None:
        return False

    unit = (POINTS_PER_INCH / frame.user_unit) ** 2
    density = _pixel_density(grid)

    return density * unit < _FINE_DPI**2 and any(
        _pixel_density(mark) > density * _MAX_DETAIL_LOSS**2
        for mark, ratio in images
        if ratio >= _MIN_DETAIL_RATIO
    )


def _source_quality(grid: Mark | None) -> int | None:
    if grid is None or grid.image is None:
        return None

    support = inspect_image(grid.image)

    if support.encoding != ImageEncoding.JPX:
        return support.jpeg_quality

    # JPEG 2000 kalitesini yazmaz; piksel başına düşen bitten anlaşılır.
    bits = 8 * len(grid.image.read_raw_bytes())
    is_lossy = bits < grid.size[0] * grid.size[1] * _LOSSY_JPX_BITS

    return _LOSSY_JPX_QUALITY if is_lossy else None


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
