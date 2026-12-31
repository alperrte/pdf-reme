"""Paketli yazı tiplerinin gömme izni, harf biçimleri ve alt küme adı."""

from pathlib import Path

import pikepdf
import pytest

import pdf_reme
from pdf_reme.infrastructure.pdf.fonts.embedding import (
    LIBERATION_SANS,
    FontFile,
    FontStack,
    MissingCharactersError,
)

_FONTS = Path(pdf_reme.__file__).parent / "resources" / "fonts"
_EMBEDDABLE = [
    *(
        _FONTS / f"Liberation{family}-{style}.ttf"
        for family in ("Sans", "Serif", "Mono")
        for style in ("Regular", "Bold")
    ),
    _FONTS / "fallback" / "NotoSans-Regular.ttf",
    _FONTS / "fallback" / "NotoSans-Bold.ttf",
]
# fsType 8: yalnızca düzenlenebilir gömme; kurulabilir gömme izni yok.
_EDITABLE_ONLY = _FONTS / "fallback" / "DroidSansFallback.ttf"
_SANS = _EMBEDDABLE[0]


def _table_record(data, tag):
    """Font dosyasındaki tablo kaydının yeri."""
    count = int.from_bytes(data[4:6], "big")

    return next(
        at
        for at in range(12, 12 + 16 * count, 16)
        if data[at : at + 4] == tag
    )


def _patched(tmp_path, change):
    data = bytearray(_SANS.read_bytes())
    change(data, _table_record(data, b"OS/2"))
    path = tmp_path / "patched.ttf"
    path.write_bytes(data)

    return FontFile(path, bold=False)


@pytest.mark.parametrize("path", _EMBEDDABLE, ids=lambda path: path.stem)
def test_bundled_latin_fonts_may_be_embedded(path):
    assert FontFile(path, bold=False).is_embeddable


def test_font_without_installable_permission_is_not_embeddable():
    assert not FontFile(_EDITABLE_ONLY, bold=False).is_embeddable


@pytest.mark.parametrize("bits", [0x1, 0x2, 0x4, 0x8, 0x100, 0x200])
def test_every_restricting_bit_forbids_embedding(tmp_path, bits):
    def set_bits(data, record):
        table = int.from_bytes(data[record + 8 : record + 12], "big")
        data[table + 8 : table + 10] = bits.to_bytes(2, "big")

    assert not _patched(tmp_path, set_bits).is_embeddable


def test_unknown_permission_forbids_embedding(tmp_path):
    def drop_table(data, record):
        data[record : record + 4] = b"OS/3"

    assert not _patched(tmp_path, drop_table).is_embeddable


@pytest.mark.parametrize("path", _EMBEDDABLE, ids=lambda path: path.stem)
def test_no_two_characters_of_an_embeddable_font_share_a_glyph(path):
    """Böyle bir çift olsaydı biri yedek fonta düşerdi."""
    font = FontFile(path, bold=False)
    characters = map(chr, range(0x20, 0x3000))

    assert all(
        font.glyph(character) is not None
        for character in characters
        if not font.missing(character) and character not in "\u200c\u200d"
    )


def test_shared_glyph_belongs_to_the_plain_character():
    """Kangxi kökü "⼀" ile "一" aynı biçimdir; ToUnicode tek birini yazar."""
    font = FontFile(_EDITABLE_ONLY, bold=False)

    assert font.glyph("\u4e00") is not None
    assert font.glyph("\u2f00") is None


def test_character_outside_the_font_has_no_glyph():
    assert FontFile(_SANS, bold=False).glyph("\u20ba") is None


def test_subset_name_follows_its_content():
    font = FontFile(_SANS, bold=False)
    letters = {font.glyph(letter): letter for letter in "Şu"}
    other = {font.glyph("a"): "a"}

    with pikepdf.new() as pdf:
        names = [
            str(font.embed(pdf, characters).BaseFont)
            for characters in (letters, letters, other)
        ]

    assert names[0] == names[1] != names[2]
    assert all(name.endswith("+LiberationSans-Regular") for name in names)


def test_missing_characters_are_named_without_a_text_in_the_message():
    with pytest.raises(MissingCharactersError) as error:
        FontStack(LIBERATION_SANS, False).lay_out("a😀b😀")

    assert error.value.characters == "😀"
    assert "😀" not in str(error.value)
