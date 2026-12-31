"""Yeni metnin paketli yazı tipleriyle yazılması."""

import re
from pathlib import Path

import pikepdf
import pytest
import uharfbuzz as hb
from pikepdf import Dictionary
from pypdf import PdfReader
from PySide6.QtPdf import QPdfDocument

import pdf_reme
from pdf_reme.domain.text.characters import is_simple
from pdf_reme.infrastructure.pdf.fonts.embedding import FontStack
from pdf_reme.infrastructure.pdf.fonts.font_style import FontStyle
from pdf_reme.infrastructure.pdf.fonts.substitution import (
    SubstitutionError,
    SubstitutionProblem,
    embed,
    loses_italic,
    substitute,
)

_FONTS = Path(pdf_reme.__file__).parent / "resources" / "fonts"
_STYLES = {
    "sans": (FontStyle(), "LiberationSans-Regular"),
    "serif": (FontStyle(is_serif=True), "LiberationSerif-Regular"),
    "mono": (FontStyle(is_fixed_pitch=True), "LiberationMono-Regular"),
    "fixed serif": (
        FontStyle(is_serif=True, is_fixed_pitch=True),
        "LiberationMono-Regular",
    ),
    "bold": (FontStyle(is_bold=True), "LiberationSans-Bold"),
    "bold serif": (
        FontStyle(is_serif=True, is_bold=True),
        "LiberationSerif-Bold",
    ),
    "italic": (FontStyle(is_italic=True), "LiberationSans-Italic"),
    "italic serif": (
        FontStyle(is_serif=True, is_italic=True),
        "LiberationSerif-Italic",
    ),
    "italic mono": (
        FontStyle(is_fixed_pitch=True, is_italic=True),
        "LiberationMono-Italic",
    ),
    "bold italic": (
        FontStyle(is_bold=True, is_italic=True),
        "LiberationSans-BoldItalic",
    ),
    "bold italic serif": (
        FontStyle(is_serif=True, is_bold=True, is_italic=True),
        "LiberationSerif-BoldItalic",
    ),
    "bold italic mono": (
        FontStyle(is_fixed_pitch=True, is_bold=True, is_italic=True),
        "LiberationMono-BoldItalic",
    ),
}
_ALPHABET = (
    "ABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ"
    "abcçdefgğhıijklmnoöprsştuüvyz"
    "QWXqwx"
    "ÂÎÛâîû"
    "0123456789"
    ".,;:!?'\"()[]-–—/%&@+= "
    "₺€$"
)
_PLAIN = FontStyle()
_TEXTS = (
    "İstanbul Teknik Üniversitesi",
    "Doğuş Üniversitesi",
    "Öğrenci İşleri Müdürlüğü",
    "Türkiye Cumhuriyeti",
    "Çağrı ŞİMŞEK",
    "İIıi",
    "1.250,75 ₺",
)
_BFCHAR_BLOCK = re.compile(rb"beginbfchar(.*?)endbfchar", re.DOTALL)
_BFCHAR = re.compile(rb"<([0-9A-F]{4})> <([0-9A-F]+)>")


def _characters(runs):
    """Yazı tipi → {harf numarası: metni}."""
    result = {}

    for run in runs:
        result.setdefault(run.font, {}).update(run.glyphs)

    return result


def _write(path, text, style=_PLAIN):
    runs = substitute(text, style)
    characters = _characters(runs)

    with pikepdf.new() as pdf:
        names = {font: f"/F{at}" for at, font in enumerate(characters)}
        page = pdf.add_blank_page(page_size=(595, 842)).obj
        page.Resources = Dictionary(
            Font=Dictionary(
                {
                    name: embed(pdf, font, characters[font])
                    for font, name in names.items()
                }
            )
        )
        shown = " ".join(
            f"{names[run.font]} 20 Tf "
            f"<{''.join(f'{glyph:04X}' for glyph, _ in run.glyphs)}> Tj"
            for run in runs
        )
        page.Contents = pdf.make_stream(
            f"BT 40 700 Td {shown} ET".encode("ascii")
        )
        pdf.save(path, deterministic_id=True)

    return runs


def _qt_text(path):
    document = QPdfDocument()
    document.load(str(path))

    try:
        return document.getAllText(0).text()
    finally:
        document.close()


def _hmtx_width(font_file, glyph):
    """Binde bir cinsinden genişlik, doğrudan `hmtx` tablosundan."""
    face = hb.Face(hb.Blob.from_file_path(str(font_file)))
    count = int.from_bytes(face.reference_table("hhea").data[34:36], "big")
    at = 4 * min(glyph, count - 1)
    advance = int.from_bytes(
        face.reference_table("hmtx").data[at : at + 2], "big"
    )

    return round(advance * 1000 / face.upem)


def _refusal(text):
    with pytest.raises(SubstitutionError) as error:
        substitute(text, _PLAIN)

    return error.value.reason


@pytest.mark.parametrize(("style", "name"), _STYLES.values(), ids=_STYLES)
def test_family_follows_the_style(style, name):
    (run,) = substitute("Ağrı", style)

    assert run.font.name == name


@pytest.mark.parametrize(("style", "name"), _STYLES.values(), ids=_STYLES)
def test_whole_turkish_alphabet_can_be_written(style, name):
    runs = substitute(_ALPHABET, style)
    written = "".join(text for run in runs for _, text in run.glyphs)

    assert written == _ALPHABET
    # Yalnızca Liberation'da olmayan lira işareti yedekten gelir.
    fallback = "NotoSans-Bold" if style.is_bold else "NotoSans-Regular"
    assert {
        text
        for run in runs
        if run.font.name != name
        for _, text in run.glyphs
    } == {"₺"}
    assert {run.font.name for run in runs} == {name, fallback}


@pytest.mark.parametrize("text", _TEXTS)
@pytest.mark.parametrize(
    "style", [style for style, _ in _STYLES.values()], ids=_STYLES
)
def test_saved_text_reads_back_letter_for_letter(tmp_path, text, style):
    path = tmp_path / "o.pdf"
    runs = _write(path, text, style)

    assert PdfReader(path).pages[0].extract_text() == text
    assert _qt_text(path) == text

    with pikepdf.open(path) as pdf:
        fonts = pdf.pages[0].obj.Resources.Font

        for at, (font, characters) in enumerate(_characters(runs).items()):
            embedded = fonts[f"/F{at}"]
            written = {
                int(code, 16): bytes.fromhex(value.decode()).decode("utf-16-be")
                for block in _BFCHAR_BLOCK.findall(
                    embedded.ToUnicode.read_bytes()
                )
                for code, value in _BFCHAR.findall(block)
            }
            entries = list(embedded.DescendantFonts[0].W)
            widths = {
                int(glyph): int(width[0])
                for glyph, width in zip(entries[::2], entries[1::2])
            }
            (source,) = _FONTS.rglob(f"{font.name}.ttf")

            assert written == characters
            assert widths == {
                glyph: _hmtx_width(source, glyph) for glyph in characters
            }

            for run in runs:
                if run.font is font:
                    total = sum(widths[glyph] for glyph, _ in run.glyphs)
                    assert run.width == pytest.approx(total / 1000)


@pytest.mark.parametrize(("style", "name"), _STYLES.values(), ids=_STYLES)
def test_only_a_letter_from_an_upright_fallback_loses_the_slant(style, name):
    """Liberation'da lira işareti yoktur; yedeğin eğik türü paketlenmez."""
    assert not loses_italic("Çağrı ŞİMŞEK", style)
    assert loses_italic("5 ₺", style) is style.is_italic


def test_empty_text_loses_no_slant():
    assert not loses_italic("", FontStyle(is_italic=True))


def test_same_input_gives_the_same_bytes(tmp_path):
    for name in ("first.pdf", "second.pdf"):
        _write(tmp_path / name, "Öğrenci İşleri 1.250,75 ₺")

    first = (tmp_path / "first.pdf").read_bytes()

    assert first == (tmp_path / "second.pdf").read_bytes()


def test_decomposed_input_is_composed():
    assert substitute("g\u0306", FontStyle()) == substitute("ğ", FontStyle())


def test_no_break_space_is_written():
    runs = substitute("1\u00a0000 TL", FontStyle())

    assert "".join(text for _, text in runs[0].glyphs) == "1\u00a0000 TL"


def test_empty_text_needs_no_font():
    assert substitute("", FontStyle()) == ()


@pytest.mark.parametrize(
    "text",
    [
        "שלום",
        "مرحبا",
        "क्षत्रिय",
        "ที่",
        # Önceden birleşik karşılığı olmayan işaretli harf.
        "q\u0307",
        "a\u200db",
        "a\u202eb",
        "a\tb",
        # Doğru yazılıp yazılamadığı bilinmeyen yazı.
        "Պայման",
    ],
)
def test_text_that_needs_shaping_is_refused(text):
    assert _refusal(text) is SubstitutionProblem.COMPLEX_SCRIPT


@pytest.mark.parametrize("text", ["a😀", "\u2e80\U0001fbf0"])
def test_character_without_any_font_is_refused(text):
    assert _refusal(text) is SubstitutionProblem.UNSUPPORTED_CHARACTER


@pytest.mark.parametrize("text", ["合同", "ファイル", "Ek 一"])
def test_character_only_in_a_restricted_font_is_refused(text):
    assert _refusal(text) is SubstitutionProblem.NOT_EMBEDDABLE


def test_restricted_font_is_not_embedded():
    *_, last = FontStack("LiberationSans", False).fonts()

    with pikepdf.new() as pdf, pytest.raises(SubstitutionError) as error:
        embed(pdf, last, {last.glyph("一"): "一"})

    assert error.value.reason is SubstitutionProblem.NOT_EMBEDDABLE


@pytest.mark.parametrize("character", "aİışΩЖ合かﬁ1₺%- \u00a0")
def test_side_by_side_script_is_simple(character):
    assert is_simple(character)


@pytest.mark.parametrize(
    "character", ["א", "ع", "٣", "क", "ก", "\u0301", "\u200d", "\n"]
)
def test_other_script_is_not_simple(character):
    assert not is_simple(character)
