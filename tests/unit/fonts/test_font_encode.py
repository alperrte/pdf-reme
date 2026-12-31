"""Yeni metin için yalnızca doğru çizileceği kanıtlanan kodlar verilir."""

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name

from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.fonts.embedding import FONT_DIRECTORY
from pdf_reme.infrastructure.pdf.fonts.font_reader import read_font
from pdf_reme.infrastructure.pdf.fonts.font_style import FontStyle
from pdf_reme.infrastructure.pdf.fonts.sfnt import SfntProgram
from tests.unit.fonts.font_programs import cff

WIDTHS = {"A": 700, "B": 650, "C": 600}
# `post` tablosunun ad taşımayan sürümü.
NO_NAMES = b"\0\3\0\0"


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


def codes(font, text, *seen, selected=()):
    found = font.encode(text, seen, frozenset(selected))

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


def test_codes_are_preferred_in_the_given_order(pdf):
    encoding = Dictionary(
        BaseEncoding=Name.WinAnsiEncoding, Differences=Array([ord("C"), Name.A])
    )
    font = open_font(
        subset(pdf, {"A": (700, True)}, {**WIDTHS, "C": 700}, encoding)
    )

    assert codes(font, "A", b"C", b"A") == b"C"
    assert codes(font, "A", b"A", b"C") == b"A"


def test_code_whose_glyph_is_missing_is_not_reused(pdf):
    """Belge kodu "B" diye kullanmış olsa da ekrana kutu çizilir."""
    font = open_font(subset(pdf, {"A": (700, True)}))

    assert codes(font, "AB", b"A", b"B") is None


def test_small_capital_does_not_write_a_plain_letter(pdf):
    encoding = Dictionary(
        BaseEncoding=Name.WinAnsiEncoding,
        Differences=Array([ord("A"), Name("/B.sc")]),
    )
    glyphs = {"B.sc": (700, True), "B": (650, True)}
    font = open_font(subset(pdf, glyphs, encoding=encoding))

    assert codes(font, "B", b"A", b"B") == b"B"
    assert codes(font, "B", b"A") == b"B"
    # Seçimdeki küçük büyük harf sessizce düz harfe çevrilmez.
    assert codes(font, "B", b"A", b"B", selected=[b"A"]) is None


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


PLAIN, SMALL_CAPITAL = "a", "A"


def nameless(*, has_table):
    """Harf adları, istenirse karakter tablosu da silinmiş font ve harf
    sıraları."""
    data = (FONT_DIRECTORY / "LiberationSans-Regular.ttf").read_bytes()
    program = SfntProgram(data)
    places = {letter: program.unicode_cmap[ord(letter)] for letter in "aA"}
    listed = set(program.unicode_cmap.values())
    unlisted = next(
        glyph
        for glyph in range(1, program.glyph_count)
        if glyph not in listed and not program.is_blank(glyph)
    )
    names = program.table(b"post")
    data = data.replace(names, NO_NAMES + names[len(NO_NAMES) :])

    if not has_table:
        return data.replace(b"cmap", b"cmaq", 1), places

    # Küçük büyük harf tabloda bulunmaz.
    return data, {PLAIN: places[PLAIN], SMALL_CAPITAL: unlisted}


def letters_read_as_a(pdf, data, places):
    """Bütün `places` harflerini "a" diye okutan iki baytlık font ve kodları."""
    program = SfntProgram(data)
    table = b"".join(b"<%04X> <0061>\n" % glyph for glyph in places.values())
    widths = Array()

    for glyph in places.values():
        widths.extend([glyph, Array([round(program.advance(glyph) * 1000)])])

    font = Dictionary(
        Type=Name.Font,
        Subtype=Name.Type0,
        BaseFont=Name.Sample,
        Encoding=Name("/Identity-H"),
        ToUnicode=pdf.make_stream(
            b"1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
            b"%d beginbfchar\n%sendbfchar\nendcmap" % (len(places), table)
        ),
        DescendantFonts=Array(
            [
                Dictionary(
                    Type=Name.Font,
                    Subtype=Name.CIDFontType2,
                    BaseFont=Name.Sample,
                    CIDSystemInfo=Dictionary(),
                    CIDToGIDMap=Name.Identity,
                    W=widths,
                    FontDescriptor=Dictionary(
                        Flags=4, FontFile2=pdf.make_stream(data)
                    ),
                )
            ]
        ),
    )

    return open_font(font), *(
        places[letter].to_bytes(2) for letter in (PLAIN, SMALL_CAPITAL)
    )


def test_two_forms_of_a_letter_are_not_mixed_up(pdf):
    """Belge iki kodu da "a" diye okutur; hangisinin düz harf olduğunu
    program da söylemez."""
    font, plain, small = letters_read_as_a(pdf, *nameless(has_table=False))

    assert codes(font, "a", small, plain) is None
    assert codes(font, "a", small, plain, selected=[small]) == small
    assert codes(font, "a", small, plain, selected=[small, plain]) is None


def test_font_table_tells_the_plain_letter_from_its_other_form(pdf):
    font, plain, small = letters_read_as_a(pdf, *nameless(has_table=True))

    assert codes(font, "a", small, plain) == plain
    assert codes(font, "a", small) is None


@pytest.mark.parametrize("has_plain", [True, False])
def test_named_letter_of_the_program_exposes_its_other_form(pdf, has_plain):
    """Belge adsız bir şekle "A" diyor; program başka bir şekli "A" diye
    adlandırmışsa bu, düz harf değildir."""
    encoding = Dictionary(
        BaseEncoding=Name.WinAnsiEncoding,
        Differences=Array([ord("C"), Name("/g5")]),
    )
    glyphs = {"g5": (650, True)} | ({"A": (700, True)} if has_plain else {})
    font = subset(pdf, glyphs, {**WIDTHS, "C": 650}, encoding)
    font.ToUnicode = pdf.make_stream(
        b"1 begincodespacerange <00> <FF> endcodespacerange\n"
        b"2 beginbfchar <41> <0041> <43> <0041> endbfchar\nendcmap"
    )
    font = open_font(font)

    assert codes(font, "A", b"C") == (b"A" if has_plain else b"C")
    assert codes(font, "A", b"C", selected=[b"C"]) == (
        None if has_plain else b"C"
    )


def test_narrow_space_is_not_taken_for_the_plain_one(pdf):
    encoding = Dictionary(
        BaseEncoding=Name.WinAnsiEncoding,
        Differences=Array([ord("B"), Name.space, Name("/g5")]),
    )
    font = subset(
        pdf,
        {"space": (250, False), "g5": (60, False)},
        {**WIDTHS, "B": 250, "C": 60},
        encoding,
    )
    font.ToUnicode = pdf.make_stream(
        b"1 begincodespacerange <00> <FF> endcodespacerange\n"
        b"2 beginbfchar <42> <0020> <43> <0020> endbfchar\nendcmap"
    )

    assert codes(open_font(font), " ", b"C", b"B") == b"B"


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
