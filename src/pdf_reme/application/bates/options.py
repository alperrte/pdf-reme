"""Bates numaralandırma seçenekleri."""

import unicodedata
from dataclasses import dataclass, field
from enum import Enum

MAX_AFFIX_LENGTH = 40
MIN_DIGITS = 1
MAX_DIGITS = 12
MAX_START = 10**MAX_DIGITS - 1
MIN_STEP = 1
MAX_STEP = 1000
MIN_FONT_SIZE = 4
MAX_FONT_SIZE = 72
MAX_MARGIN_MM = 100
MIN_OPACITY = 10
MAX_OPACITY = 100

Color = tuple[int, int, int]

BLACK: Color = (0, 0, 0)
WHITE: Color = (255, 255, 255)

# Arap ve Hint yazılarında harflerin birleşmesini belirler; kendileri
# görünmez.
JOIN_CONTROLS = frozenset({"\u200c", "\u200d"})
# Birleşen yazılar İbraniceden sonraki bloklardadır.
_FIRST_JOINING_LETTER = 0x0590


class BatesPosition(str, Enum):
    TOP_LEFT = "top_left"
    TOP_CENTER = "top_center"
    TOP_RIGHT = "top_right"
    MIDDLE_LEFT = "middle_left"
    MIDDLE_CENTER = "middle_center"
    MIDDLE_RIGHT = "middle_right"
    BOTTOM_LEFT = "bottom_left"
    BOTTOM_CENTER = "bottom_center"
    BOTTOM_RIGHT = "bottom_right"


class BatesFont(str, Enum):
    SANS = "sans"
    SERIF = "serif"
    MONO = "mono"


class PageScope(str, Enum):
    ALL = "all"
    ODD = "odd"
    EVEN = "even"
    CUSTOM = "custom"


@dataclass(frozen=True)
class BatesFormat:
    """Numaranın yazılışı: ZETA-000001, DOSYA-000001-2026."""

    prefix: str = ""
    suffix: str = ""
    # Daha uzun sayı kesilmez, olduğu gibi yazılır.
    digits: int = 6

    def __post_init__(self) -> None:
        # Türkçe harfler tek karakter olarak yazılır: "g" + "˘" → "ğ".
        object.__setattr__(self, "prefix", _normalized(self.prefix))
        object.__setattr__(self, "suffix", _normalized(self.suffix))
        _check_range(self.digits, MIN_DIGITS, MAX_DIGITS)

        for affix in (self.prefix, self.suffix):
            if not is_valid_affix(affix):
                raise ValueError("Ön ek veya son ek geçersiz.")

    def text(self, number: int) -> str:
        return f"{self.prefix}{number:0{self.digits}d}{self.suffix}"


@dataclass(frozen=True)
class BatesStyle:
    position: BatesPosition = BatesPosition.BOTTOM_RIGHT
    margin_x_mm: float = 10
    margin_y_mm: float = 10
    font: BatesFont = BatesFont.SANS
    font_size: float = 10
    bold: bool = False
    color: Color = BLACK
    # Yazının arkasındaki kutunun rengi; None: kutu yok.
    background: Color | None = None
    opacity: int = MAX_OPACITY
    # Büyük sayfada yazı ve kenar boşluğu sayfayla birlikte büyür.
    scale_with_page: bool = False
    # Seçili konumu dolu olan sayfada numara boş bir konuma yazılır.
    avoid_overlap: bool = False

    def __post_init__(self) -> None:
        _check_range(self.margin_x_mm, 0, MAX_MARGIN_MM)
        _check_range(self.margin_y_mm, 0, MAX_MARGIN_MM)
        _check_range(self.font_size, MIN_FONT_SIZE, MAX_FONT_SIZE)
        _check_range(self.opacity, MIN_OPACITY, MAX_OPACITY)


@dataclass(frozen=True)
class BatesOptions:
    format: BatesFormat = field(default_factory=BatesFormat)
    style: BatesStyle = field(default_factory=BatesStyle)
    start: int = 1
    step: int = 1
    scope: PageScope = PageScope.ALL
    # Yalnızca CUSTOM'da: 1'den başlayan sayfa numaraları.
    pages: frozenset[int] | None = None
    # Kapalıysa numara, belgeler arasında kesintisiz sürer.
    restart_per_document: bool = False
    # Numaralanmayan sayfalar da numara tüketir.
    count_skipped_pages: bool = False

    def __post_init__(self) -> None:
        _check_range(self.start, 0, MAX_START)
        _check_range(self.step, MIN_STEP, MAX_STEP)

        if (self.scope == PageScope.CUSTOM) != bool(self.pages):
            raise ValueError("Sayfa seçimi geçersiz.")

    def includes(self, page_number: int) -> bool:
        if self.scope == PageScope.CUSTOM:
            return page_number in self.pages

        if self.scope == PageScope.ALL:
            return True

        return (page_number % 2 == 1) == (self.scope == PageScope.ODD)


def is_valid_affix(text: str) -> bool:
    """Numarada görünmeyen veya satırı bozan karakter olamaz."""
    return len(text) <= MAX_AFFIX_LENGTH and not any(
        not _joins(previous)
        if character in JOIN_CONTROLS
        else unicodedata.category(character).startswith("C")
        or unicodedata.category(character) in ("Zl", "Zp")
        for previous, character in zip(f" {text}", text)
    )


def _joins(character: str) -> bool:
    return ord(character) >= _FIRST_JOINING_LETTER and unicodedata.category(
        character
    ).startswith(("L", "M"))


def _normalized(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _check_range(value: float, low: float, high: float) -> None:
    if not low <= value <= high:
        raise ValueError("Numaralandırma değeri geçersiz.")
