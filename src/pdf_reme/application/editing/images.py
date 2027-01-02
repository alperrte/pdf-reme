"""Sayfadaki görsellerin seçilmesi, eklenmesi ve değiştirilmesinde kullanılan
değerler."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum

from pdf_reme.application.editing.refusal import RefusalReason
from pdf_reme.domain.document.geometry import Box, Matrix, Quad
from pdf_reme.domain.document.occurrences import ImageOccurrence
from pdf_reme.domain.document.source import PageReference

UNIT_SQUARE = Box(0, 0, 1, 1)
# Konabilecek en küçük görselin kenarı, punto.
MIN_IMAGE_SIDE = 1.0
# Eklenebilecek en büyük görsel.
MAX_IMAGE_PIXELS = 64_000_000


class ImageAction(Enum):
    """Her işlem ayrı değerlendirilir: biri yapılamayan görselde öbürleri
    yapılabilir."""

    TRANSFORM = "transform"
    CROP = "crop"
    REPLACE = "replace"
    DELETE = "delete"
    DUPLICATE = "duplicate"
    EXPORT = "export"


class ImageFormat(str, Enum):
    JPEG = "JPEG"
    JPEG_2000 = "JPEG 2000"
    PNG = "PNG"
    WEBP = "WebP"
    BMP = "BMP"
    TIFF = "TIFF"
    JBIG2 = "JBIG2"
    FAX = "CCITT"
    # PDF'in kendi kayıpsız örnek dizisi.
    BITMAP = "Bitmap"


class ExportMode(Enum):
    # Belgede saklanan görselin tamamı; kırpılmış alanlar dahildir.
    ORIGINAL = "original"
    # Kırpma, döndürme ve aynalama uygulanmış hali.
    VISIBLE = "visible"


class ExportLoss(Enum):
    """Dışarı aktarılan dosyanın, belgedeki görselden eksiği."""

    # Renkler ekranın renk uzayına çevrildi.
    COLOR_SPACE = "color_space"
    # Kanal başına 8 bitten fazlası yazılmadı.
    BIT_DEPTH = "bit_depth"


@dataclass(frozen=True, slots=True)
class ImagePlacement:
    """Görselin sayfadaki yeri."""

    # Görselin birim karesinden kullanıcı uzayına.
    matrix: Matrix
    # Birim karenin görünen kısmı; None ise tamamı.
    crop: Box | None = None

    @property
    def quad(self) -> Quad:
        """Görselin tamamının yeri."""
        return UNIT_SQUARE.transformed(self.matrix)

    @property
    def outline(self) -> Quad:
        """Görünen kısmın yeri."""
        return (self.crop or UNIT_SQUARE).transformed(self.matrix)


@dataclass(frozen=True, slots=True)
class PageImage:
    occurrence: ImageOccurrence
    placement: ImagePlacement


@dataclass(frozen=True, slots=True)
class ImageSelection:
    page: PageReference
    # Sayfanın `content.images` dizisindeki yeri.
    index: int


@dataclass(frozen=True, slots=True)
class Picture:
    """Satır satır, yukarıdan aşağıya RGBA pikseller."""

    width: int
    height: int
    data: bytes | bytearray = field(repr=False)


@dataclass(frozen=True, slots=True)
class ImageDescription:
    """Seçilen görselin panelde gösterilen bilgileri."""

    width: int
    height: int
    format: ImageFormat
    has_transparency: bool
    # Belgede aynı veriyi kullanan başka bir yer var.
    is_shared: bool
    # Boş olmayan nedenler o işlemi engeller.
    refusals: Mapping[ImageAction, frozenset[RefusalReason]]
    # Sürüklerken gösterilen, kırpılmamış ve küçültülmüş hali.
    picture: Picture | None = None

    def allows(self, action: ImageAction) -> bool:
        return not self.refusals.get(action)


@dataclass(frozen=True, slots=True, eq=False)
class NewImage:
    """Sayfaya konmaya hazır görsel: okunmuş bir dosya veya belgedeki bir
    görselin kopyası."""

    # Kullanıcının göreceği yöndeki boyutu, piksel.
    width: int
    height: int
    format: ImageFormat
    has_transparency: bool
    picture: Picture
    # Görsel verisinin birim karesinden, doğru yönde duran birim kareye.
    orientation: Matrix
    # İçeriğini yalnızca onu üreten taraf bilir.
    payload: object = field(repr=False)
    # Kopyalanan görselin kırpması ve sayfadaki yeri.
    placement: ImagePlacement | None = None


@dataclass(frozen=True, slots=True)
class ImageChange:
    """`placement`, görselin yeni yeridir; `replacement` varsa onun."""

    placement: ImagePlacement
    replacement: NewImage | None = None
