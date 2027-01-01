"""Raster sıkıştırma için kaynak sayfalarının QtPdf ile görüntüye
çevrilmesi."""

import math
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import pikepdf
from pikepdf import Array, Dictionary, Name, Stream, String
from PIL import Image
from PySide6.QtCore import QFile, QIODevice, QSize
from PySide6.QtGui import QImage
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.infrastructure.pdf.drawable_images import is_drawable
from pdf_reme.infrastructure.pdf.page_drawing import draw_page
from pdf_reme.infrastructure.pdf.pdf_source import (
    open_compressible_source,
)

POINTS_PER_INCH = 72
# QtPdf kutu boyutlarını tek duyarlıklı sayıyla verir.
PAGE_SIZE_TOLERANCE_POINTS = 0.5
# Sayfa başına bellek sınırı (yaklaşık A4'te 450 DPI).
MAX_PAGE_PIXELS = 20_000_000
# JPEG kenar sınırı 65500 pikseldir.
MAX_PAGE_SIDE_PIXELS = 30_000
MIN_RASTER_DPI = 36


def raster_unavailable(message: str) -> CompressionError:
    return CompressionError(
        CompressionErrorReason.RASTER_UNAVAILABLE,
        message,
    )


def visible_page_size(page: pikepdf.Page) -> tuple[float, float]:
    """Sayfanın ekranda göründüğü boyut (punto): CropBox, MediaBox,
    Rotate ve UserUnit birlikte."""
    media = _rectangle(page.mediabox)
    crop = _rectangle(page.cropbox)
    width = min(media[2], crop[2]) - max(media[0], crop[0])
    height = min(media[3], crop[3]) - max(media[1], crop[1])

    if width <= 0 or height <= 0:
        raise raster_unavailable("Sayfa boyutu geçersiz.")

    if page.rotation % 180:
        width, height = height, width

    unit = user_unit(page)

    return width * unit, height * unit


def user_unit(page: pikepdf.Page) -> float:
    return float(page.obj.get("/UserUnit", 1))


def render_size(
    width_points: float,
    height_points: float,
    dpi: float,
    *,
    min_dpi: float = MIN_RASTER_DPI,
) -> tuple[int, int]:
    """Sayfanın piksel boyutu; sınırı aşan sayfada DPI en çok `min_dpi`
    değerine düşer."""
    width = width_points * dpi / POINTS_PER_INCH
    height = height_points * dpi / POINTS_PER_INCH
    scale = min(
        1.0,
        math.sqrt(MAX_PAGE_PIXELS / (width * height)),
        MAX_PAGE_SIDE_PIXELS / max(width, height),
    )

    if scale == 1.0:
        return max(1, round(width)), max(1, round(height))

    if dpi * scale < min_dpi:
        raise raster_unavailable("Sayfa görüntüye çevrilemeyecek kadar büyük.")

    return max(1, int(width * scale)), max(1, int(height * scale))


def raster_page_content(width: float, height: float) -> bytes:
    """Raster sayfanın tek içeriği: sayfayı kaplayan görsel."""
    return f"q {width:.4f} 0 0 {height:.4f} 0 0 cm /Im0 Do Q".encode()


@contextmanager
def open_document(path: Path) -> Iterator[QPdfDocument]:
    # Yol ile yüklenen belge close() sonrasında da dosyayı kilitli tutar;
    # tutamaç bu yüzden burada açılıp kapatılır.
    file = QFile(str(path))

    if not is_drawable(path) or not file.open(
        QIODevice.OpenModeFlag.ReadOnly
    ):
        raise raster_unavailable("PDF görüntüye çevrilemedi.")

    document = QPdfDocument()

    try:
        document.load(file)

        if document.status() != QPdfDocument.Status.Ready:
            raise raster_unavailable("PDF görüntüye çevrilemedi.")

        yield document
    finally:
        document.close()
        file.close()


@contextmanager
def open_with_widgets(path: Path) -> Iterator[QPdfDocument]:
    """Belgeyi, form alanlarının kayıtlı görünümleri de çizilecek
    biçimde açar."""
    with (
        pikepdf.open(path) as pdf,
        TemporaryDirectory(
            prefix="pdf-reme-",
            ignore_cleanup_errors=True,
        ) as directory,
    ):
        drawable = path

        if _expose_widgets(pdf):
            drawable = Path(directory) / "drawable.pdf"
            pdf.save(drawable, fix_metadata_version=False)

        with open_document(drawable) as document:
            yield document


@contextmanager
def open_drawable_source(
    source: Path,
) -> Iterator[tuple[pikepdf.Pdf, QPdfDocument]]:
    """Kaynağı hem yapısı hem çizimi için açar. Görünen içeriği güvenle
    çizilemeyecek belgede CompressionError yükseltir."""
    with (
        open_compressible_source(source) as pdf,
        TemporaryDirectory(
            prefix="pdf-reme-",
            ignore_cleanup_errors=True,
        ) as directory,
    ):
        _refuse_undrawable(pdf)
        drawable = source

        if _expose_widgets(pdf):
            drawable = Path(directory) / "drawable.pdf"
            pdf.save(drawable, fix_metadata_version=False)

        with open_document(drawable) as document:
            _check_geometry(pdf, document)

            yield pdf, document


def render_page(
    document: QPdfDocument,
    index: int,
    size: tuple[int, int],
) -> Image.Image:
    """Sayfayı annotation görünümleriyle, beyaz zemine çizer."""
    rendered = draw_page(document, index, QSize(*size), annotations=True)

    if rendered.isNull():
        raise raster_unavailable(
            f"PDF sayfası görüntüye çevrilemedi: {index + 1}"
        )

    rendered = rendered.convertToFormat(QImage.Format.Format_RGBA8888)
    layer = Image.frombuffer(
        "RGBA",
        size,
        rendered.constBits(),
        "raw",
        "RGBA",
        rendered.bytesPerLine(),
        1,
    )
    # QtPdf zemini saydam bırakır.
    page = Image.new("RGB", size, "white")
    page.paste(layer, mask=layer)

    return page


def _rectangle(box) -> tuple[float, float, float, float]:
    left, bottom, right, top = (float(value) for value in box)

    return (
        min(left, right),
        min(bottom, top),
        max(left, right),
        max(bottom, top),
    )


def _check_geometry(
    pdf: pikepdf.Pdf,
    document: QPdfDocument,
) -> None:
    """İki kütüphane belgeyi farklı yorumluyorsa çizime güvenilmez."""
    if document.pageCount() != len(pdf.pages):
        raise raster_unavailable("PDF sayfaları okunamadı.")

    for index, page in enumerate(pdf.pages):
        unit = user_unit(page)
        # QtPdf, UserUnit'i hesaba katmaz.
        expected = [value / unit for value in visible_page_size(page)]
        drawn = document.pagePointSize(index).toTuple()

        if any(
            abs(a - b) > PAGE_SIZE_TOLERANCE_POINTS
            for a, b in zip(expected, drawn)
        ):
            raise raster_unavailable("PDF sayfa boyutları okunamadı.")


def _refuse_undrawable(pdf: pikepdf.Pdf) -> None:
    """Rasterda sessizce kaybolacak içerik varsa belgeyi reddeder."""
    form = pdf.Root.get("/AcroForm")
    stale = False

    if form is not None:
        if "/XFA" in form:
            raise raster_unavailable("XFA formu görüntüye çevrilemez.")

        # Görünümler güncel değil; yeniden üretmek Türkçe gibi WinAnsi
        # dışı karakterleri bozar.
        stale = bool(form.get("/NeedAppearances", False))

    for page in pdf.pages:
        for annotation in page.obj.get("/Annots", []):
            if _would_lose_text(annotation, stale):
                raise raster_unavailable(
                    "Form alanı veya not görünümü eksik; değer kaybolabilir."
                )

    if any(_is_unembedded_cid_font(item) for item in pdf.objects):
        raise raster_unavailable(
            "Gömülü olmayan font görüntüye güvenle çevrilemez."
        )


def _would_lose_text(annotation, stale: bool) -> bool:
    subtype = annotation.get("/Subtype")

    if subtype not in (Name.Widget, Name.FreeText):
        return False

    appearance = annotation.get("/AP")
    normal = (
        appearance.get("/N") if isinstance(appearance, Dictionary) else None
    )

    if subtype == Name.FreeText:
        return normal is None and bool(str(annotation.get("/Contents", "")))

    value = _field_value(annotation)

    if isinstance(value, Name):
        if value == Name.Off:
            return False

        state = annotation.get("/AS", Name.Off)

        return (
            stale
            or normal is None
            or (state != Name.Off and str(state) not in normal)
        )

    if isinstance(value, (String, Array, Stream)):
        filled = isinstance(value, Stream) or bool(
            len(value) if isinstance(value, Array) else str(value)
        )

        return filled and (stale or not isinstance(normal, Stream))

    return False


def _field_value(widget):
    """/V, alanın kendisinde veya üst alanlarında olabilir."""
    seen = set()

    while isinstance(widget, Dictionary) and widget.objgen not in seen:
        if "/V" in widget:
            return widget["/V"]

        if widget.is_indirect:
            seen.add(widget.objgen)

        widget = widget.get("/Parent")

    return None


def _is_unembedded_cid_font(item) -> bool:
    """Bu fontların yerine konacak sistem fontu yoksa metin boş çizilir."""
    if not isinstance(item, Dictionary) or item.get("/Subtype") not in (
        Name.CIDFontType0,
        Name.CIDFontType2,
    ):
        return False

    descriptor = item.get("/FontDescriptor")

    return descriptor is None or not any(
        key in descriptor
        for key in ("/FontFile", "/FontFile2", "/FontFile3")
    )


def _expose_widgets(pdf: pikepdf.Pdf) -> bool:
    """QtPdf form alanlarını çizmez; bellekteki kopyada sıradan
    annotation yapılınca kayıtlı görünümleri çizilir."""
    exposed = False

    for page in pdf.pages:
        for annotation in page.obj.get("/Annots", []):
            if annotation.get("/Subtype") == Name.Widget:
                annotation["/Subtype"] = Name.Stamp
                exposed = True

    return exposed
