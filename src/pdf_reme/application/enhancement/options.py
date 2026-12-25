"""Tarama iyileştirme seçenekleri ve hazır profiller."""

from dataclasses import dataclass
from enum import Enum

MIN_LEVEL = 0
MAX_LEVEL = 100
MIN_TONE = -100
MAX_TONE = 100
MIN_THRESHOLD = 1
MAX_THRESHOLD = 254
DEFAULT_THRESHOLD = 150
# Bundan büyük açılar eğiklik değil, sayfa yönüdür.
MAX_SKEW_ANGLE = 15.0


class EnhancementProfile(str, Enum):
    AUTO = "auto"
    TEXT = "text"
    BLACK_WHITE = "black_white"
    FADED = "faded"
    COLOR = "color"
    CUSTOM = "custom"


class ColorMode(str, Enum):
    ORIGINAL = "original"
    GRAYSCALE = "grayscale"
    BLACK_WHITE = "black_white"


class ThresholdMode(str, Enum):
    ADAPTIVE = "adaptive"
    MANUAL = "manual"


class DeskewMode(str, Enum):
    OFF = "off"
    AUTO = "auto"
    MANUAL = "manual"


class EdgeMode(str, Enum):
    KEEP = "keep"
    # Tarayıcının koyu kenarları beyazlatılır; sayfa boyutu değişmez.
    CLEAN = "clean"
    # Sayfa, içeriğin çevresine küçültülür.
    CROP = "crop"


@dataclass(frozen=True)
class ImageAdjustments:
    """Tek bir sayfa görüntüsüne uygulanacak kesin değerler."""

    color_mode: ColorMode = ColorMode.ORIGINAL
    # 0: kâğıda dokunma, 100: kâğıt bembeyaz, gölge ve sararma giderilmiş.
    background: int = 0
    denoise: int = 0
    sharpness: int = 0
    brightness: int = 0
    contrast: int = 0
    threshold_mode: ThresholdMode = ThresholdMode.ADAPTIVE
    # Yalnızca MANUAL eşikte: bu değerden koyu pikseller siyah olur.
    threshold: int = DEFAULT_THRESHOLD

    def __post_init__(self) -> None:
        for value in (self.background, self.denoise, self.sharpness):
            _check_range(value, MIN_LEVEL, MAX_LEVEL)

        for value in (self.brightness, self.contrast):
            _check_range(value, MIN_TONE, MAX_TONE)

        _check_range(self.threshold, MIN_THRESHOLD, MAX_THRESHOLD)


@dataclass(frozen=True)
class ScanEnhancementOptions:
    profile: EnhancementProfile = EnhancementProfile.AUTO
    # AUTO'da None: değerler her sayfanın içeriğinden çıkarılır.
    adjustments: ImageAdjustments | None = None
    deskew: DeskewMode = DeskewMode.AUTO
    # MANUAL'de saat yönünün tersine derece.
    angle: float = 0.0
    edges: EdgeMode = EdgeMode.CLEAN
    # 1'den başlayan sayfa numaraları; None bütün sayfalar.
    pages: tuple[int, ...] | None = None
    # Tarama içermeyen sayfaların görüntüye çevrilmesine açık izin.
    allow_page_raster: bool = False

    def __post_init__(self) -> None:
        if (self.adjustments is None) != (
            self.profile == EnhancementProfile.AUTO
        ):
            raise ValueError("Profil ve ayar değerleri uyuşmuyor.")

        if abs(self.angle) > MAX_SKEW_ANGLE:
            raise ValueError("Döndürme açısı geçersiz.")

        if self.pages is not None and not self.pages:
            raise ValueError("Sayfa seçimi geçersiz.")

    def includes(self, page_number: int) -> bool:
        return self.pages is None or page_number in self.pages


def _check_range(value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise ValueError("İyileştirme değeri geçersiz.")
