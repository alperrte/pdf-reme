from dataclasses import dataclass
from enum import Enum


class ColorMode(str, Enum):
    ORIGINAL = "original"
    GRAYSCALE = "grayscale"
    BLACK_WHITE = "black_white"


@dataclass(frozen=True)
class ColorConversionSummary:
    mode: ColorMode
    source_size_bytes: int
    # False ise belgede çevrilen renk yoktur.
    changed: bool
    # Güvenle çevrilemediği için renkli bırakılan sayfa sayısı.
    original_color_pages: int = 0
    # Siyah-beyaz istenip ayrıntı kaybolmasın diye gri yapılan sayfa sayısı.
    gray_pages: int = 0
