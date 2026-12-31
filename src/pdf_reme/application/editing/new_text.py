"""Sayfaya eklenen yeni metnin ve var olan metne istenen biçimin modeli."""

from dataclasses import dataclass, fields
from enum import Enum

from pdf_reme.domain.document.geometry import Point, Quad
from pdf_reme.domain.document.text import Color, ColorSpace
from pdf_reme.domain.document.values import (
    DocumentValueError,
    finite_number,
    require_type,
)

_FULL_TURN = 360


class FontFamily(Enum):
    """Paketli yazı tipi aileleri."""

    SANS = "sans"
    SERIF = "serif"
    MONO = "mono"


class TextAlignment(Enum):
    LEFT = "left"
    CENTER = "center"
    RIGHT = "right"


@dataclass(frozen=True, slots=True)
class NewText:
    """Ölçüler ve konum sayfanın kullanıcı uzayındadır."""

    # Satırlar "\n" ile ayrılır.
    text: str
    # İlk satırın üst hizasında, hizalamanın dayandığı nokta: sola hizalıda
    # sol uç, ortalıda orta, sağa hizalıda sağ uç.
    position: Point
    family: FontFamily
    size: float
    color: Color
    is_bold: bool = False
    is_italic: bool = False
    alignment: TextAlignment = TextAlignment.LEFT
    # Yazı yönü, saat yönünün tersine derece; dönük sayfada metni dik
    # göstermek için sayfa dönüşü kadar verilir.
    rotation: float = 0

    def __post_init__(self) -> None:
        require_type(self.text, str)
        require_type(self.position, Point)
        require_type(self.family, FontFamily)
        require_type(self.alignment, TextAlignment)
        require_type(self.is_bold, bool)
        require_type(self.is_italic, bool)

        if not self.text.strip():
            raise DocumentValueError("Eklenecek metin boş.")

        object.__setattr__(self, "size", _size(self.size))
        _require_rgb(self.color)
        object.__setattr__(
            self, "rotation", finite_number(self.rotation) % _FULL_TURN
        )


@dataclass(frozen=True, slots=True)
class TextFormat:
    """Var olan metnin istenen biçimi; None olan özellik değişmez."""

    family: FontFamily | None = None
    # Sayfada görünen yazı boyutu, kullanıcı uzayında.
    size: float | None = None
    color: Color | None = None
    is_bold: bool | None = None
    is_italic: bool | None = None

    def __post_init__(self) -> None:
        for field, kind in (
            (self.family, FontFamily),
            (self.is_bold, bool),
            (self.is_italic, bool),
        ):
            if field is not None:
                require_type(field, kind)

        if self.size is not None:
            object.__setattr__(self, "size", _size(self.size))

        if self.color is not None:
            _require_rgb(self.color)

    @property
    def is_empty(self) -> bool:
        return all(getattr(self, item.name) is None for item in fields(self))


@dataclass(frozen=True, slots=True)
class PlacedText:
    """Eklenen metnin sayfada kapladığı yer. Ölçüler kullanıcı uzayındadır."""

    text: NewText
    box: Quad
    # Yazıldığı paketli yazı tipleri.
    fonts: tuple[str, ...]
    # Eğik istendi ama harflerden en az birinin eğik türü yok.
    lost_italic: bool


@dataclass(frozen=True, slots=True)
class SelectedStyle:
    """Belgedeki metnin görünüşü; `TextFormat` ile aynı ölçülerdedir."""

    # Belgede yoksa boştur.
    font_name: str
    family: FontFamily
    size: float
    # Okunamayan renk (desen gibi) None'dır.
    color: Color | None
    is_bold: bool
    is_italic: bool


def _size(value: float) -> float:
    size = finite_number(value)

    if size <= 0:
        raise DocumentValueError(f"Yazı boyutu sıfırdan büyük olmalı: {size}")

    return size


def _require_rgb(color: Color) -> None:
    require_type(color, Color)

    if color.space is not ColorSpace.RGB:
        raise DocumentValueError("Yazı rengi RGB olmalı.")
