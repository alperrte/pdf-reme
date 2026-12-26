from dataclasses import dataclass
from enum import Enum

from pdf_reme.application.color_mode import ColorMode

MIN_DPI = 36
MAX_DPI = 600
MIN_QUALITY = 10
MAX_QUALITY = 100


class CompressionProfile(str, Enum):
    LIGHT = "light"
    BALANCED = "balanced"
    STRONG = "strong"
    CUSTOM = "custom"


@dataclass(frozen=True)
class PdfCompressionOptions:
    profile: CompressionProfile
    min_dpi: int
    max_dpi: int
    image_quality: int
    target_size_bytes: int | None = None
    allow_raster_fallback: bool = False
    color_mode: ColorMode = ColorMode.ORIGINAL
    # Hedef boyut için Custom'da girilen kalitenin altına inilebilir.
    allow_quality_reduction: bool = False

    def __post_init__(self) -> None:
        if not MIN_DPI <= self.min_dpi <= MAX_DPI:
            raise ValueError(
                "Minimum DPI 36 ile 600 arasında olmalıdır."
            )

        if not MIN_DPI <= self.max_dpi <= MAX_DPI:
            raise ValueError(
                "Maximum DPI 36 ile 600 arasında olmalıdır."
            )

        if self.min_dpi > self.max_dpi:
            raise ValueError(
                "Minimum DPI, maximum DPI değerinden büyük olamaz."
            )

        if not MIN_QUALITY <= self.image_quality <= MAX_QUALITY:
            raise ValueError(
                "Görsel kalitesi 10 ile 100 arasında olmalıdır."
            )

        if (
            self.target_size_bytes is not None
            and self.target_size_bytes <= 0
        ):
            raise ValueError(
                "Hedef dosya boyutu sıfırdan büyük olmalıdır."
            )