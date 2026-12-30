"""Uygulamayla gelen fontlardan okunan ölçüler ve harf adları."""

from dataclasses import dataclass
from functools import cache
from pathlib import Path

import uharfbuzz as hb

_DIRECTORY = Path(__file__).parents[3] / "resources" / "fonts"
_GLYPH_SPACE = 1000
# Genişlikleri standart fontlarla aynı olan karşılıklar. Times'ın eğik
# türlerinin harfleri farklı genişliktedir; paketli karşılıkları yoktur.
_STANDARD_FONTS = {
    "/Helvetica": "LiberationSans-Regular",
    "/Helvetica-Oblique": "LiberationSans-Regular",
    "/Helvetica-Bold": "LiberationSans-Bold",
    "/Helvetica-BoldOblique": "LiberationSans-Bold",
    "/Times-Roman": "LiberationSerif-Regular",
    "/Times-Bold": "LiberationSerif-Bold",
    "/Courier": "LiberationMono-Regular",
    "/Courier-Oblique": "LiberationMono-Regular",
    "/Courier-Bold": "LiberationMono-Bold",
    "/Courier-BoldOblique": "LiberationMono-Bold",
}
_FIXED_PITCH = "LiberationMono"
# Liberation'ın Adobe ölçülerinden ayrıldığı karakterler.
_DIFFERENT_WIDTHS = frozenset("·¯÷±µ◊∂∑√ďťľ")
_NAMES_FROM = "LiberationSans-Regular"
# Adobe Glyph List'te başka bir karakter olan ad.
_DIFFERENT_NAMES = frozenset({"radicalex"})
# Liberation'ın Adobe adıyla değil Unicode numarasıyla adlandırdığı harfler.
_LIGATURES = {"ff": "ﬀ", "fi": "ﬁ", "fl": "ﬂ", "ffi": "ﬃ", "ffl": "ﬄ"}


@dataclass(frozen=True, slots=True)
class StandardFont:
    # Yazı boyutuna oranla.
    ascent: float
    descent: float
    widths: dict[str, float]


@cache
def standard_font(name: str) -> StandardFont | None:
    """Belgede ölçüsü yazılmayan standart 14 fonttan biri. Ölçüsü kesin
    bilinmeyen karakter `widths` içinde yer almaz."""
    file = _STANDARD_FONTS.get(name)

    if file is None:
        return None

    font = _font(file)
    units = font.face.upem
    extents = font.get_font_extents("ltr")
    widths = {
        chr(code): round(
            font.get_glyph_h_advance(font.get_nominal_glyph(code))
            * _GLYPH_SPACE
            / units
        )
        / _GLYPH_SPACE
        for code in font.face.unicodes
    }

    if not file.startswith(_FIXED_PITCH):
        for character in _DIFFERENT_WIDTHS:
            widths.pop(character, None)

    return StandardFont(
        extents.ascender / units, extents.descender / units, widths
    )


@cache
def character_names() -> dict[str, str]:
    """Adobe harf adlarının karşılıkları. İki karakterde kullanılan ad ilk
    karakterindir: `space` bölünmez boşluk değildir."""
    font = _font(_NAMES_FROM)
    names: dict[str, str] = {}

    for code in sorted(font.face.unicodes):
        name = font.glyph_to_string(font.get_nominal_glyph(code))
        names.setdefault(name, chr(code))

    for name in _DIFFERENT_NAMES:
        names.pop(name, None)

    return names | _LIGATURES


def _font(file: str) -> hb.Font:
    return hb.Font(
        hb.Face(hb.Blob.from_file_path(str(_DIRECTORY / f"{file}.ttf")))
    )
