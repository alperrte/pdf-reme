"""Tek baytlık kodların ve PDF harf adlarının Unicode karşılıkları.

Karşılığı kesin olmayan kod veya ad için None döner; tahmin edilmez."""

import re
import unicodedata
from dataclasses import dataclass, field

from pdf_reme.infrastructure.pdf.fonts.bundled_fonts import character_names
from pdf_reme.infrastructure.pdf.fonts.glyph_list import adobe_glyphs

STANDARD = "/StandardEncoding"
_FIRST_PRINTABLE = 0x20
_CODES = range(_FIRST_PRINTABLE, 0x100)
# Python tablosunun PDF'ten ayrıldığı yerler (ISO 32000-1, Ek D.2). None,
# PDF'te tanımsız koddur.
_WIN_ANSI_CHANGES = {0x7F: None, 0xA0: " ", 0xAD: "-"}
_MAC_ROMAN_CHANGES = {
    **dict.fromkeys(
        (
            0x7F, 0xAD, 0xB0, 0xB2, 0xB3, 0xB6, 0xB7, 0xB8, 0xB9, 0xBA, 0xBD,
            0xC3, 0xC5, 0xC6, 0xD7, 0xF0,
        )
    ),
    0xCA: " ",
    0xDB: "¤",
}  # fmt: skip
# Adobe standart kodlamasının ikinci yarısı; yer almayan kodlar tanımsızdır.
_STANDARD_HIGH = {
    0xA1: "¡¢£⁄¥ƒ§¤'“«‹›ﬁﬂ",
    0xB1: "–†‡·",
    0xB6: "¶•‚„”»…‰",
    0xBF: "¿",
    0xC1: "`´ˆ˜¯˘˙¨",
    0xCA: "˚¸",
    0xCD: "˝˛ˇ—",
    0xE1: "Æ",
    0xE3: "ª",
    0xE8: "ŁØŒº",
    0xF1: "æ",
    0xF5: "ı",
    0xF8: "łøœß",
}
_STANDARD_QUOTES = {0x27: "’", 0x60: "‘"}
_LIGATURE_SEPARATOR = "_"
_UNI_NAME = re.compile(r"uni((?:[0-9A-F]{4})+)")
_U_NAME = re.compile(r"u([0-9A-F]{4,6})")
_UTF16_DIGITS = 4
# Denetim, atanmamış, özel kullanım ve vekil karakterler metin değildir.
_NOT_TEXT = frozenset({"Cc", "Cn", "Co", "Cs"})
_REPLACEMENT = "\ufffd"


def _from_codec(codec: str, changes: dict[int, str | None]) -> dict[int, str]:
    table = {}

    for code in _CODES:
        character = changes.get(
            code, bytes([code]).decode(codec, errors="ignore")
        )

        if character:
            table[code] = character

    return table


def _standard() -> dict[int, str]:
    table = {code: chr(code) for code in range(_FIRST_PRINTABLE, 0x7F)}
    table |= _STANDARD_QUOTES

    for start, characters in _STANDARD_HIGH.items():
        table |= dict(enumerate(characters, start))

    return table


ENCODINGS = {
    "/WinAnsiEncoding": _from_codec("cp1252", _WIN_ANSI_CHANGES),
    "/MacRomanEncoding": _from_codec("mac_roman", _MAC_ROMAN_CHANGES),
    STANDARD: _standard(),
}


@dataclass(frozen=True, slots=True)
class FontEncoding:
    """Belgenin tek baytlık font için yazdığı kodlama."""

    texts: dict[int, str]
    # `/Differences` dizisinin adları; karşılığı bilinmeyenler dahil.
    names: dict[int, str] = field(default_factory=dict)
    # Yazmadığı kodları gömülü fontun kendi kodlamasına mı bırakıyor?
    is_built_in: bool = False


def readable_text(text: str) -> str | None:
    """Metin olmayan karakter içeren değer bilinmiyor sayılır."""
    if not text or any(
        character == _REPLACEMENT
        or unicodedata.category(character) in _NOT_TEXT
        for character in text
    ):
        return None

    return text


def glyph_name_text(name: str) -> str | None:
    """Adobe Glyph List kuralı: noktadan sonrası biçimdir, alt çizgi birleşik
    harfin parçalarını ayırır. `name` baştaki / olmadan verilir."""
    parts = [
        _component(part)
        for part in name.partition(".")[0].split(_LIGATURE_SEPARATOR)
    ]

    return None if None in parts else readable_text("".join(parts))


def _component(name: str) -> str | None:
    known = character_names().get(name) or adobe_glyphs().get(name)

    if known is not None:
        return known

    if match := _UNI_NAME.fullmatch(name):
        digits = match[1]
        units = [
            digits[start : start + _UTF16_DIGITS]
            for start in range(0, len(digits), _UTF16_DIGITS)
        ]

        return "".join(chr(int(unit, 16)) for unit in units)

    if match := _U_NAME.fullmatch(name):
        code = int(match[1], 16)

        return chr(code) if code <= 0x10FFFF else None

    return None
