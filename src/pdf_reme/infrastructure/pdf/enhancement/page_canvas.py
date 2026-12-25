"""Sayfanın tarama katmanının bulunması ve kendi pikselleriyle, yeniden
örneklenmeden çizilmesi."""

import math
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
# Renkli sayfada tepe bellek bunun yaklaşık on katı bayttır.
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
    # Bu sıradan sonraki metin ve çizimler görüntünün üstünde kalır.
    overlay_from: float
    has_overlay: bool
    is_bilevel: bool
    # Ekran uzayından (punto) piksele, y yukarı.
    to_pixels: np.ndarray
    width: int
    height: int
    # Çözünürlüğü belirleyen görsel kayıplı sıkıştırılmışsa JPEG kalitesi.
    source_quality: int | None = None
    # Boyanması gereken görsel alanları, ekran uzayında.
    opaque_areas: tuple[Rect, ...] = ()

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
        return mark.kind == MarkKind.IMAGE or mark.order <= self.overlay_from

    def in_overlay(self, mark: Mark) -> bool:
        return not self.in_picture(mark)


def inspect_page(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    allow_raster: bool,
) -> PageLayout:
    frame = PageFrame.of(page)
    marks = read_marks(pdf, page)
    images = [
        (mark, _coverage(mark, frame))
        for mark in marks
        if mark.kind == MarkKind.IMAGE
    ]
    covering = max(
        (mark.order for mark, ratio in images if ratio >= _COVERING_RATIO),
        default=0,
    )
    overlay = [
        mark
        for mark in marks
        if mark.kind != MarkKind.IMAGE
        and mark.visible
        and mark.order > covering
    ]
    scanned = min(1.0, sum(ratio for _, ratio in images))

    if not overlay and scanned >= _MIN_SCAN_RATIO:
        treatment = (
            PageTreatment.IMAGE if len(images) == 1 else PageTreatment.COMPOSITE
        )
    elif scanned >= _MIN_MIXED_SCAN_RATIO and _is_light(overlay):
        treatment = PageTreatment.IMAGE
    elif allow_raster:
        treatment = PageTreatment.RASTER
    else:
        raise PageSkipped(SkipReason.NO_SCAN)

    if treatment == PageTreatment.RASTER or not overlay:
        overlay = []
        overlay_from = math.inf
    else:
        overlay_from = covering

    grid = _grid_image(images)
    to_pixels = _pixel_grid(frame, grid, treatment == PageTreatment.RASTER)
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
        overlay_from=overlay_from,
        has_overlay=bool(overlay),
        is_bilevel=treatment != PageTreatment.RASTER
        and all(mark.is_bilevel for mark, _ in images),
        to_pixels=to_pixels @ translation(-left, -bottom),
        width=width,
        height=height,
        source_quality=_source_quality(grid),
        opaque_areas=tuple(
            UNIT_SQUARE.transform(mark.ctm @ frame.to_display)
            for mark, ratio in images
            if mark.is_opaque and ratio
        ),
    )


def draw_canvas(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    layout: PageLayout,
) -> np.ndarray:
    """Görüntüye alınan çizimler: gri (y, x) veya RGB (y, x, 3)."""
    with pikepdf.new() as single:
        single.pages.append(page)
        copy = single.pages[0]
        copy_layers(pdf, single)
        content = rewrite_content(single, copy, layout.in_picture)
        view = operands(layout.frame.to_display @ layout.to_pixels)
        data = b"q %s cm\n%s\nQ" % (
            " ".join(f"{value:.6f}" for value in view).encode(),
            content.data,
        )

        for key in list(copy.obj.keys()):
            if key != "/Type" and key != "/Parent":
                del copy.obj[key]

        copy.obj["/MediaBox"] = pikepdf.Array(
            [0, 0, layout.width, layout.height]
        )
        copy.obj["/Resources"] = content.resources
        copy.obj["/Contents"] = single.make_stream(data)
        buffer = BytesIO()
        single.save(buffer, compress_streams=False)

    image = _draw_pdf(buffer.getvalue(), (layout.width, layout.height))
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

    for area in layout.opaque_areas:
        box = area.transform(layout.to_pixels)
        left, right = max(0, _floor(box.left)), max(1, _ceil(box.right))
        top = max(0, layout.height - _ceil(box.top))
        bottom = max(1, layout.height - _floor(box.bottom))
        drawn = rgba[top:bottom, left:right, 3]

        if drawn.size and not drawn.any():
            raise PageSkipped(SkipReason.UNREADABLE)


def copy_layers(source: pikepdf.Pdf, target: pikepdf.Pdf) -> None:
    """Hangi katmanların gizli olduğu sayfada değil, belgede yazar."""
    layers = source.Root.get("/OCProperties")

    if layers is not None:
        target.Root["/OCProperties"] = target.copy_foreign(
            source.make_indirect(layers)
        )


def render_pdf(
    data: bytes,
    size: tuple[int, int],
    annotations: bool = False,
) -> np.ndarray:
    """Bellekteki PDF'in ilk sayfası, beyaz zeminde RGB."""
    return image_pixels(_draw_pdf(data, size, annotations))


def _draw_pdf(
    data: bytes,
    size: tuple[int, int],
    annotations: bool = False,
) -> QImage:
    document = QPdfDocument()
    # `source`, belge kapanana kadar yaşamalıdır.
    source = QByteArray(data)
    device = QBuffer(source)
    device.open(QIODevice.OpenModeFlag.ReadOnly)

    try:
        document.load(device)

        return _draw_page(document, 0, size, annotations)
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


def _drop_gray_channels(pixels: np.ndarray) -> np.ndarray:
    red, green, blue = cv2.split(pixels)

    if np.array_equal(red, green) and np.array_equal(green, blue):
        return red

    return pixels


def _coverage(mark: Mark, frame: PageFrame) -> float:
    drawn = UNIT_SQUARE.transform(mark.ctm).intersect(frame.visible)
    box = UNIT_SQUARE.transform(mark.ctm)

    if not box.area or not drawn.area:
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
    en yüksek çözünürlüklü olan (katmanlı taramada metin maskesi)."""
    candidates = [
        (mark, ratio)
        for mark, ratio in images
        if ratio > 0 and min(mark.size) > 1
    ]

    if not candidates:
        return None

    large = [item for item in candidates if item[1] >= _MIN_GRID_RATIO]

    if large:
        return max(large, key=lambda item: _pixel_density(item[0]))[0]

    return max(candidates, key=lambda item: item[1])[0]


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
