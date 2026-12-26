from dataclasses import dataclass
from pathlib import Path

from pdf_reme.application.color_mode import ColorConversionSummary
from pdf_reme.application.compression.estimate import (
    PdfCompressionEstimate,
)
from pdf_reme.application.compression.options import (
    CompressionProfile,
)
from pdf_reme.application.compression.selection import (
    OriginalPreservedReason,
    is_within_target,
)
from pdf_reme.application.compression.target_optimizer import (
    TargetReachability,
)
from pdf_reme.application.pdf_analysis import PdfAnalysisResult


@dataclass(frozen=True)
class CompressionOutcome:
    """Yayınlanan dosyanın sonucu. Orijinal korunduysa değişen görsel
    yoktur; atlanan ve desteklenmeyen sayıları denemeden gelir. Sayfalar
    görüntüye çevrildiyse (`rasterized`) üç görsel sayısı da sıfırdır."""

    source_path: Path
    output_path: Path

    original_size_bytes: int
    output_size_bytes: int
    page_count: int

    profile: CompressionProfile
    target_size_bytes: int | None
    attempt_count: int
    # Hedefe taban ayarında da ulaşılamadı.
    floor_reached: bool

    # None ise belge sıkıştırılmıştır.
    original_preserved_reason: OriginalPreservedReason | None
    rasterized: bool

    changed_image_count: int
    skipped_image_count: int
    unsupported_image_count: int

    elapsed_seconds: float

    # Renk dönüşümü istenmediyse None.
    conversion: ColorConversionSummary | None = None

    # Atlanan görsellerden seçilen sınırları zaten aşmayanlar ve yeniden
    # kodlanınca küçülmeyenler.
    within_limits_image_count: int = 0
    no_gain_image_count: int = 0

    @property
    def original_preserved(self) -> bool:
        return self.original_preserved_reason is not None

    @property
    def saved_bytes(self) -> int:
        return max(
            0,
            self.original_size_bytes - self.output_size_bytes,
        )

    @property
    def savings_percent(self) -> float:
        if self.original_size_bytes <= 0:
            return 0.0

        return round(
            self.saved_bytes / self.original_size_bytes * 100,
            2,
        )

    @property
    def target_reached(self) -> bool | None:
        if self.target_size_bytes is None:
            return None

        return is_within_target(
            self.output_size_bytes,
            self.target_size_bytes,
        )

    @property
    def target_excess_bytes(self) -> int:
        if self.target_size_bytes is None:
            return 0

        return max(
            0,
            self.output_size_bytes - self.target_size_bytes,
        )


@dataclass(frozen=True, slots=True)
class CompressionForecast:
    """Sıkıştırmadan önceki tahmin. `analysis` saklanıp başka
    seçeneklerle tahmin, PDF yeniden taranmadan istenebilir."""

    analysis: PdfAnalysisResult
    estimate: PdfCompressionEstimate
    # Hedef boyut verilmediyse None. Görüntüye çevirme hesaba katılmaz.
    reachability: TargetReachability | None
    # Hedef boyut verildiyse taban ayarının tahmini.
    smallest: PdfCompressionEstimate | None = None
