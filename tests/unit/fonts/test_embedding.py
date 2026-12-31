"""Paketli yazı tiplerinin gömme izni, harf biçimleri ve alt küme adı."""

from hashlib import sha256
from pathlib import Path

import pikepdf
import pytest
import uharfbuzz as hb

import pdf_reme
from pdf_reme.infrastructure.pdf.fonts.embedding import (
    LIBERATION_MONO,
    LIBERATION_SANS,
    LIBERATION_SERIF,
    FontFile,
    FontStack,
    MissingCharactersError,
)
from pdf_reme.infrastructure.pdf.fonts.outline import outline

_FONTS = Path(pdf_reme.__file__).parent / "resources" / "fonts"
_EMBEDDABLE = [
    *(
        _FONTS / f"Liberation{family}-{style}.ttf"
        for family in ("Sans", "Serif", "Mono")
        for style in ("Regular", "Bold", "Italic", "BoldItalic")
    ),
    _FONTS / "fallback" / "NotoSans-Regular.ttf",
    _FONTS / "fallback" / "NotoSans-Bold.ttf",
]
# fsType 8: yalnızca düzenlenebilir gömme; kurulabilir gömme izni yok.
_EDITABLE_ONLY = _FONTS / "fallback" / "DroidSansFallback.ttf"
_SANS = _EMBEDDABLE[0]
# github.com/liberationfonts/liberation-fonts 2.1.5 resmî arşivindeki dosyalar.
_LIBERATION_DIGESTS = {
    "LiberationMono-Bold": "bd62a0672d0b9b6710b01df434c80ad54fa5f0835207eb7b17b7a761463067bb",
    "LiberationMono-BoldItalic": "79451f3c09fe25116098853b7a2ca6e2436220ccc11af022979adbcf195be130",
    "LiberationMono-Italic": "605c01c711b44480a7508d349dfbf3264e81fa43d69e61cfa7d10b86e764c4d1",
    "LiberationMono-Regular": "f2b83c763e8afd21709333370bed4774337fae82267937e2b5aea7e2fbd922c1",
    "LiberationSans-Bold": "788abee4c806d660e8aee46689dd8540cd4bb98da03dcc9d171ce3efd99a9173",
    "LiberationSans-BoldItalic": "698da70fc191cc5f33ad4d6d3fe830fe4624b898ea2e3169955928b7c491f1ee",
    "LiberationSans-Italic": "e5bae5c4cde31f22142753855f4f8fb86da6ff39955ed3c0a11248b0d16948b0",
    "LiberationSans-Regular": "76d04c18ea243f426b7de1f3ad208e927008f961dc5945e5aad352d0dfde8ee8",
    "LiberationSerif-Bold": "d754ba427cfe0bca54ae052384baa8f842da5bd6550ad4da024ac441e7a7d5ce",
    "LiberationSerif-BoldItalic": "f17db8af71e24d2066b587546021d4f0b296be389512b658dec3c09affeb11a7",
    "LiberationSerif-Italic": "0e3dea9f8d613e006ccfa62201f33e265d19167bd0907725c3e145368b04fc2e",
    "LiberationSerif-Regular": "058ea80864aef09a23f45cbec2bb5400bc3dfbdea01c3f10538a21fcb497fb74",
}
# Aile → (PDF bayrakları, eğik türün açısı).
_DESCRIPTORS = {
    LIBERATION_SANS: (32, -12),
    LIBERATION_SERIF: (34, -16.33),
    LIBERATION_MONO: (33, -12),
}
_ITALIC_FLAG = 64
_TURKISH = "çğıöşüÇĞİÖŞÜ"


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


def test_bundled_liberation_files_are_the_released_ones():
    assert {
        path.stem: sha256(path.read_bytes()).hexdigest()
        for path in _FONTS.glob("Liberation*.ttf")
    } == _LIBERATION_DIGESTS


@pytest.mark.parametrize("italic", [False, True], ids=["upright", "italic"])
@pytest.mark.parametrize("bold", [False, True], ids=["regular", "bold"])
@pytest.mark.parametrize("family", _DESCRIPTORS)
def test_every_style_is_embedded_as_a_described_subset(family, bold, italic):
    font = next(FontStack(family, bold, italic=italic).fonts())
    letters = {font.glyph(letter): letter for letter in _TURKISH}
    flags, angle = _DESCRIPTORS[family]
    style = ("Bold" if bold else "") + ("Italic" if italic else "")

    with pikepdf.new() as pdf:
        embedded = font.embed(pdf, letters)
        descriptor = embedded.DescendantFonts[0].FontDescriptor
        program = descriptor.FontFile2.read_bytes()

        assert str(embedded.BaseFont).endswith(f"+{family}-{style or 'Regular'}")
        assert font.is_italic is italic
        assert int(descriptor.Flags) == flags + italic * _ITALIC_FLAG
        assert float(descriptor.ItalicAngle) == (angle if italic else 0)

    source = _FONTS / f"{font.name}.ttf"
    original = hb.Font(hb.Face(hb.Blob.from_file_path(str(source))))
    subset = hb.Font(hb.Face(program))
    unused = font.glyph("W")

    assert len(program) < source.stat().st_size // 4
    assert all(outline(subset, at) == outline(original, at) for at in letters)
    assert outline(subset, unused) != outline(original, unused)


def test_fallbacks_of_an_italic_stack_are_upright():
    _, fallback, *_ = FontStack(LIBERATION_SANS, True, italic=True).fonts()

    assert fallback.name == "NotoSans-Bold"
    assert not fallback.is_italic


def test_missing_characters_are_named_without_a_text_in_the_message():
    with pytest.raises(MissingCharactersError) as error:
        FontStack(LIBERATION_SANS, False).lay_out("a😀b😀")

    assert error.value.characters == "😀"
    assert "😀" not in str(error.value)
