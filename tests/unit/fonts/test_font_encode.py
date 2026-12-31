"""Yeni metin için yalnızca doğru çizileceği kanıtlanan kodlar verilir."""

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name

from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.fonts.font_reader import read_font
from pdf_reme.infrastructure.pdf.fonts.font_style import FontStyle
from tests.unit.fonts.font_programs import cff

WIDTHS = {"A": 700, "B": 650, "C": 600}


@pytest.fixture
def pdf():
    with pikepdf.new() as document:
        yield document


def open_font(font):
    return read_font(font, ContentBudget(ContentLimits(), lambda: None))


def subset(pdf, glyphs, widths=WIDTHS, encoding=Name.WinAnsiEncoding):
    """Yalnızca `glyphs` harflerini taşıyan gömülü Type1C font."""
    program = pdf.make_stream(cff(glyphs), {"/Subtype": Name.Type1C})

    return Dictionary(
        Type=Name.Font,
        Subtype=Name.Type1,
        BaseFont=Name("/ABCDEF+Sample-Bold"),
        Encoding=encoding,
        FirstChar=ord("A"),
        LastChar=ord("C"),
        Widths=Array([widths[letter] for letter in "ABC"]),
        FontDescriptor=Dictionary(
            Flags=32, FontFile3=program, FontName=Name("/ABCDEF+Sample-Bold")
        ),
    )


def codes(font, text, *seen):
    found = font.encode(text, frozenset(seen))

    return None if found is None else b"".join(item.code for item in found)


def test_letter_inside_the_embedded_program_may_be_new_on_the_page(pdf):
    font = open_font(subset(pdf, {"A": (700, True), "B": (650, True)}))

    assert codes(font, "BAB") == b"BAB"


@pytest.mark.parametrize(
    "glyph",
    [None, (650, False), (400, True)],
    ids=["missing", "without ink", "another width"],
)
def test_unproven_letter_is_not_written(pdf, glyph):
    glyphs = {"A": (700, True)} | ({"B": glyph} if glyph else {})
    font = open_font(subset(pdf, glyphs))

    assert codes(font, "A") == b"A"
    assert codes(font, "AB") is None


def test_code_already_drawn_on_the_page_is_preferred(pdf):
    encoding = Dictionary(
        BaseEncoding=Name.WinAnsiEncoding, Differences=Array([ord("C"), Name.A])
    )
    font = open_font(
        subset(pdf, {"A": (700, True)}, {**WIDTHS, "C": 700}, encoding)
    )

    assert codes(font, "A") == b"A"
    assert codes(font, "A", b"C") == b"C"


def test_font_outside_the_document_is_trusted_for_common_letters_only():
    font = open_font(
        Dictionary(
            Type=Name.Font,
            Subtype=Name.Type1,
            BaseFont=Name.Helvetica,
            Encoding=Name.WinAnsiEncoding,
        )
    )

    assert codes(font, "Word") == b"Word"
    assert codes(font, "Ç") == "Ç".encode("cp1252")
    assert codes(font, "ğ") is None


def test_two_byte_font_uses_only_the_codes_of_the_page(pdf):
    table = pdf.make_stream(
        b"1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
        b"2 beginbfchar <0001> <0041> <0002> <0042> endbfchar\nendcmap"
    )
    font = open_font(
        Dictionary(
            Type=Name.Font,
            Subtype=Name.Type0,
            BaseFont=Name.Sample,
            Encoding=Name("/Identity-H"),
            ToUnicode=table,
            DescendantFonts=Array(
                [
                    Dictionary(
                        Type=Name.Font,
                        Subtype=Name.CIDFontType2,
                        BaseFont=Name.Sample,
                        CIDSystemInfo=Dictionary(),
                        FontDescriptor=Dictionary(Flags=4),
                    )
                ]
            ),
        )
    )

    assert codes(font, "A", b"\0\1") == b"\0\1"
    assert codes(font, "AB", b"\0\1") is None


def test_style_is_read_without_the_subset_tag(pdf):
    font = subset(pdf, {"A": (700, True)})
    font.FontDescriptor.Flags = 32 + 2 + 1 + 64

    assert open_font(font).style == FontStyle(
        "Sample-Bold",
        is_serif=True,
        is_fixed_pitch=True,
        is_bold=True,
        is_italic=True,
    )
