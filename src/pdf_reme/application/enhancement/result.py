from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from pdf_reme.application.enhancement.options import (
    EnhancementProfile,
    ImageAdjustments,
)


class PageTreatment(str, Enum):
    # Sayfadaki tarama görüntüsü yerinde değiştirildi.
    IMAGE = "image"
    # Yalnızca görsellerden oluşan sayfa tek görüntüde birleştirildi.
    COMPOSITE = "composite"
    # Metin ve çizim içeren sayfa, izinle görüntüye çevrildi.
    RASTER = "raster"
    SKIPPED = "skipped"


class SkipReason(str, Enum):
    # Taranmış sayfa değil; yalnızca görüntüye çevirme izniyle işlenir.
    NO_SCAN = "no_scan"
    TOO_LARGE = "too_large"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class PageResult:
    page_number: int
    treatment: PageTreatment
    skip_reason: SkipReason | None = None
    # Uygulanan düzeltme, saat yönünün tersine derece.
    angle: float = 0.0
    cropped: bool = False
    # İçerik taşmasın diye sayfanın küçültülme oranı.
    scale: float = 1.0
    adjustments: ImageAdjustments | None = None
    # Çözünürlük siyah-beyaz için düşük: ince yazı kopabilir.
    is_coarse: bool = False
    # Form alanı gibi dik kalan öğeler, belirgin dönen taramaya uymuyor.
    has_upright_items: bool = False

    @property
    def enhanced(self) -> bool:
        return self.treatment != PageTreatment.SKIPPED


@dataclass(frozen=True)
class EnhancementOutcome:
    source_path: Path
    output_path: Path
    profile: EnhancementProfile
    page_count: int
    # Yalnızca seçilen sayfalar.
    pages: tuple[PageResult, ...]
    original_size_bytes: int
    output_size_bytes: int
    elapsed_seconds: float

    @property
    def size_ratio(self) -> float:
        return self.output_size_bytes / self.original_size_bytes

    @property
    def enhanced_count(self) -> int:
        return sum(page.enhanced for page in self.pages)

    @property
    def rasterized_count(self) -> int:
        return sum(
            page.treatment == PageTreatment.RASTER for page in self.pages
        )

    @property
    def deskewed_count(self) -> int:
        return sum(page.angle != 0 for page in self.pages)

    @property
    def skipped_pages(self) -> tuple[PageResult, ...]:
        return tuple(page for page in self.pages if not page.enhanced)


@dataclass(frozen=True)
class PreviewImage:
    """Sıkıştırılmamış RGB görüntü, satırlar arası boşluksuz."""

    width: int
    height: int
    data: bytes


@dataclass(frozen=True)
class PagePreview:
    before: PreviewImage
    after: PreviewImage
    result: PageResult
