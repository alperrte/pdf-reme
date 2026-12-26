from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from pdf_reme.application.color_mode import ColorConversionSummary


class UnsupportedImageReason(str, Enum):
    MASK = "mask"
    BITS_PER_COMPONENT = "bits_per_component"
    FILTER = "filter"
    COLOR_SPACE = "color_space"
    DECODE = "decode"
    # Renk dönüşümü, bileşen veya boyut uyuşmazlığı dahil.
    JPEG_ENCODING = "jpeg_encoding"
    UNREADABLE = "unreadable"


class ImageEncoding(str, Enum):
    JPEG = "jpeg"
    JPX = "jpx"
    # Kayıpsız veya sıkıştırılmamış ham örnekler.
    SAMPLES = "samples"


@dataclass(frozen=True)
class ImageSample:
    """Görselin bir bölümünün gerçek kodlayıcıyla ölçülen yoğunluğu:
    her ölçek (satır) ve kalite (sütun) için piksel başına bit."""

    scales: tuple[float, ...]
    qualities: tuple[int, ...]
    bits_per_pixel: tuple[tuple[float, ...], ...]


@dataclass(frozen=True)
class PdfImageAnalysis:
    object_id: str

    width_px: int
    height_px: int
    stream_size_bytes: int

    filters: tuple[str, ...]
    color_space: str | None
    bits_per_component: int | None

    has_smask: bool
    has_mask: bool
    is_image_mask: bool

    max_display_width_points: float | None = None
    max_display_height_points: float | None = None

    effective_dpi_x: float | None = None
    effective_dpi_y: float | None = None

    unsupported_reason: UnsupportedImageReason | None = None
    jpeg_quality: int | None = None
    # Desteklenmeyen görselde None.
    encoding: ImageEncoding | None = None
    # Başka bir görselin saydamlığını taşıyan görsel.
    is_soft_mask: bool = False
    # Yalnızca tahmin için seçilen görsellerde ölçülür.
    sample: ImageSample | None = None
    # Kaynakta sıkıştırılmamış görselin değiştirilmezse kaplayacağı yer.
    kept_size_bytes: int | None = None

    @property
    def bits_per_pixel(self) -> float:
        """Akışın piksel başına biti."""
        return (
            self.stream_size_bytes
            * 8
            / max(1, self.width_px * self.height_px)
        )


@dataclass(frozen=True)
class PageSample:
    """İnceleme belgenin tamamını değil, örnek sayfaları kapsıyor."""

    source_size_bytes: int
    # Örnek sayfaların renkleri çevrilmeden önceki boyutu.
    sample_size_bytes: int
    # Bütün sayfaların bayt toplamı / örneklenenlerinki.
    scale: float

    def whole_size(self, size_bytes: int) -> int:
        """Örneğin yeni boyutundan belgenin tamamınınkini kestirir."""
        saved = self.sample_size_bytes - size_bytes

        return max(1, round(self.source_size_bytes - self.scale * saved))


@dataclass(frozen=True)
class PdfAnalysisResult:
    source_path: Path
    file_size_bytes: int
    page_count: int

    images: tuple[PdfImageAnalysis, ...]

    text_page_count: int
    vector_page_count: int

    # Görsel olmayan her şeyin kayıttan sonra kaplayacağı yer;
    # ölçülmediyse None.
    other_bytes: int | None = None
    # Flate akışlarında örneklemeyle beklenen kayıpsız kazanç.
    flate_saving_bytes: int = 0
    # Renk dönüşümü istendiyse incelenen, dönüştürülmüş kopyadır; kaynağın
    # boyutu buradadır.
    conversion: ColorConversionSummary | None = None
    # Yalnızca hızlı ön incelemede; `images` örnek sayfalarınkidir.
    page_sample: PageSample | None = None

    @property
    def original_size_bytes(self) -> int:
        """Kullanıcının seçtiği dosyanın boyutu."""
        if self.conversion is None:
            return self.file_size_bytes

        return self.conversion.source_size_bytes

    @property
    def image_count(self) -> int:
        return len(self.images)

    @property
    def total_image_stream_bytes(self) -> int:
        return sum(
            image.stream_size_bytes
            for image in self.images
        )

    @property
    def stencil_masks(self) -> tuple[PdfImageAnalysis, ...]:
        """Tek renkle boyanan `ImageMask` görselleri; hiç değiştirilmez."""
        return tuple(image for image in self.images if image.is_image_mask)

    @property
    def stencil_mask_count(self) -> int:
        return len(self.stencil_masks)

    @property
    def stencil_mask_bytes(self) -> int:
        return sum(mask.stream_size_bytes for mask in self.stencil_masks)

    @property
    def contains_text(self) -> bool:
        return self.text_page_count > 0

    @property
    def contains_vector_graphics(self) -> bool:
        return self.vector_page_count > 0
