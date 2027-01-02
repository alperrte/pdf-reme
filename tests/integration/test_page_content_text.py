"""Metin ve grafik durumu. Beklenen yerler ISO 32000-1, 9.4.4'e göre elle
hesaplanmıştır: 10 puntoda her harf 5 birim ilerler."""

import pytest
from page_content_samples import (
    issue_counts,
    origins,
    read_page,
    simple_font,
    texts,
    write_page,
)
from pikepdf import Array, Dictionary, Name

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Box, Matrix, Point, Quad
from pdf_reme.domain.document.page_content import ContentIssueKind
from pdf_reme.domain.document.text import (
    Color,
    ColorSpace,
    TextRenderingMode,
    Unresolved,
)

BLACK = Color(ColorSpace.GRAY, (0,))
RED = Color(ColorSpace.RGB, (1, 0, 0))


@pytest.fixture
def read(tmp_path):
    def read(content, change=None):
        return read_page(
            write_page(tmp_path / "belge.pdf", content, change=change)
        )

    return read


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"100 200 Td (AB) Tj", [(100, 200), (105, 200)]),
        (b"2 Tc (ABC) Tj", [(0, 0), (7, 0), (14, 0)]),
        (b"3 Tw (A B) Tj", [(0, 0), (5, 0), (13, 0)]),
        (b"50 Tz 2 Tc (AB) Tj", [(0, 0), (3.5, 0)]),
        (b"50 Tz 3 Tw ( A) Tj", [(0, 0), (4, 0)]),
        (b"4 Ts (A) Tj -4 Ts (B) Tj", [(0, 4), (5, -4)]),
        (b"[(A) -1000 (B)] TJ", [(0, 0), (15, 0)]),
        (b"[(A) 200 (B)] TJ", [(0, 0), (3, 0)]),
        (b"50 Tz [(A) -1000 (B)] TJ", [(0, 0), (7.5, 0)]),
        (b"[-1000] TJ (A) Tj", [(10, 0)]),
        (b"(A) Tj (B) Tj", [(0, 0), (5, 0)]),
        # Td satır başına göredir; önceki yazının sonuna göre değil.
        (b"10 20 Td (AB) Tj 5 -12 Td (C) Tj", [(10, 20), (15, 20), (15, 8)]),
        (b"10 100 Td 0 -14 TD (A) Tj T* (B) Tj", [(10, 86), (10, 72)]),
        (b"12 TL 9 50 Td (A) Tj (B) '", [(9, 50), (9, 38)]),
        (
            b"12 TL 9 50 Td 2 1 (A B) \" (C) Tj",
            [(9, 38), (15, 38), (23, 38), (29, 38)],
        ),
        (b"0 1 -1 0 100 90 Tm (AB) Tj", [(100, 90), (100, 95)]),
        (b"0 1 -1 0 100 90 Tm 4 Ts (A) Tj", [(96, 90)]),
        (b"1 0 0.5 1 0 0 Tm 4 Ts (AB) Tj", [(2, 4), (7, 4)]),
        (b"2 0 0 3 7 8 Tm 1 1 Td (AB) Tj", [(9, 11), (19, 11)]),
        (b"-1 0 0 1 100 0 Tm (AB) Tj", [(100, 0), (95, 0)]),
    ],
)
def test_letters_are_placed_as_the_standard_says(read, content, expected):
    page = read(b"BT /F1 10 Tf " + content + b" ET")

    assert origins(page) == expected
    assert page.is_complete
    assert not page.unresolved_text


@pytest.mark.parametrize(
    ("matrices", "expected"),
    [
        (b"2 0 0 2 10 20 cm", [(20, 30), (30, 30)]),
        # Sonraki matris öncekinin uzayındadır.
        (b"1 0 0 1 10 0 cm 2 0 0 2 0 0 cm", [(20, 10), (30, 10)]),
        (b"2 0 0 2 0 0 cm 1 0 0 1 10 0 cm", [(30, 10), (40, 10)]),
        (b"q 9 0 0 9 9 9 cm Q", [(5, 5), (10, 5)]),
        (b"2 0 0 2 0 0 cm q 9 0 0 9 9 9 cm q Q Q", [(10, 10), (20, 10)]),
        (b"0 1 -1 0 50 0 cm", [(45, 5), (45, 10)]),
    ],
    ids=["one", "move then scale", "scale then move", "q", "nested", "turn"],
)
def test_page_matrix_applies_after_the_text_matrix(read, matrices, expected):
    page = read(matrices + b" BT /F1 10 Tf 1 0 0 1 5 5 Tm (AB) Tj ET")

    assert origins(page) == expected


def test_metric_box_and_advance_are_separate(read):
    [letter] = read(b"BT /F1 10 Tf 100 200 Td 2 Tc 3 Ts (A) Tj ET").glyphs

    assert letter.origin == Point(100, 203)
    assert letter.advance == Point(7, 0)
    # Harf aralığı harfin kendi alanına girmez.
    assert letter.quad == Box(100, 201, 105, 211).transformed(
        Matrix.identity()
    )


def test_skewed_letter_keeps_its_four_corners(read):
    [letter] = read(b"BT /F1 10 Tf 1 0 0.5 1 0 0 Tm (A) Tj ET").glyphs

    assert letter.quad == Quad(
        Point(-1, -2), Point(4, -2), Point(9, 8), Point(4, 8)
    )


def test_baseline_cannot_be_derived_from_the_box(read):
    """Aynı alanı kaplayan iki harfin taban çizgisi farklıdır; bu yüzden
    model onu ayrıca taşır."""

    def add_font(pdf):
        pdf.pages[0].Resources.Font.F2 = simple_font(
            ascent=700, descent=-300
        )

    first, second = read(
        b"BT /F1 10 Tf 0 0 Td (A) Tj /F2 10 Tf 0 1 Td (A) Tj ET", add_font
    ).glyphs

    assert first.quad == second.quad
    assert (first.origin, second.origin) == (Point(0, 0), Point(0, 1))


def test_text_matrix_is_reset_but_text_state_is_kept(read):
    page = read(
        b"BT /F1 10 Tf 2 Tc 9 9 Td (A) Tj ET BT (AB) Tj ET"
    )

    assert origins(page) == [(9, 9), (0, 0), (7, 0)]


def test_text_state_may_be_set_outside_a_text_object(read):
    page = read(b"/F1 10 Tf 2 Tc BT (AB) Tj ET")

    assert origins(page) == [(0, 0), (7, 0)]
    assert page.is_complete


def test_saved_state_covers_every_text_value(read):
    state = b"/F1 20 Tf 9 Tc 9 Tw 200 Tz 9 TL 9 Ts 1 Tr 1 0 0 rg 0 1 0 RG"
    first, second = read(
        b"/F1 10 Tf BT (A) Tj ET q " + state + b" Q BT (A) Tj ET"
    ).glyphs

    assert first.style is second.style
    assert first.origin == second.origin


def test_style_holds_what_was_set(read):
    [letter] = read(
        b"0.5 g 0 0 0 1 K BT /F1 10 Tf 1 Tc 2 Tw 50 Tz 3 Ts (A) Tj ET"
    ).glyphs
    style = letter.style

    assert (style.font.name, style.size) == ("/F1", 10)
    assert (style.character_spacing, style.word_spacing) == (1, 2)
    assert (style.horizontal_scale, style.rise) == (0.5, 3)
    assert style.fill_color == Color(ColorSpace.GRAY, (0.5,))
    assert style.stroke_color == Color(ColorSpace.CMYK, (0, 0, 0, 1))
    assert style.rendering_mode is TextRenderingMode.FILL
    assert not style.is_clipped
    assert not letter.reasons


def test_letters_share_their_style_and_source(read):
    first, second, third = read(
        b"BT /F1 10 Tf (AB) Tj 0 g (C) Tj ET"
    ).glyphs

    assert first.source is second.source
    assert first.source is not third.source
    assert first.style is second.style is third.style


def test_turkish_letters_are_read_through_the_encoding(read):
    def change(pdf):
        pdf.pages[0].Resources.Font.F1 = simple_font(
            **{
                "/Encoding": Dictionary(
                    BaseEncoding=Name.WinAnsiEncoding,
                    Differences=Array(
                        [208, Name("/Gbreve"), 221, Name("/Idotaccent")]
                        + [222, Name("/Scedilla"), 240, Name("/gbreve")]
                        + [253, Name("/dotlessi"), 254, Name("/scedilla")]
                    ),
                )
            }
        )

    page = read(
        b"BT /F1 10 Tf (\\335\\320\\336\\360\\375\\376\\347\\326\\374) Tj ET",
        change,
    )

    assert texts(page) == "İĞŞğışçÖü"
    assert [glyph.offset for glyph in page.glyphs] == list(range(9))


def _two_byte_font(mapping):
    def change(pdf):
        pdf.pages[0].Resources.Font.F1 = Dictionary(
            Type=Name.Font,
            Subtype=Name.Type0,
            BaseFont=Name("/Sentetik"),
            Encoding=Name("/Identity-H"),
            DescendantFonts=Array(
                [
                    Dictionary(
                        Type=Name.Font,
                        Subtype=Name.CIDFontType2,
                        DW=600,
                        W=Array([32, Array([400])]),
                    )
                ]
            ),
            ToUnicode=pdf.make_stream(mapping),
        )

    return change


def test_two_byte_codes_are_not_split_into_letters(read):
    """`Tw`, iki baytlık 32 koduna uygulanmaz (9.3.3)."""
    change = _two_byte_font(
        b"2 beginbfchar <0020> <0020> <0041> <00660069> endbfchar endcmap"
    )
    page = read(b"BT /F1 10 Tf 3 Tw <002000410042> Tj ET", change)

    assert origins(page) == [(0, 0), (4, 0), (10, 0)]
    assert [glyph.code for glyph in page.glyphs] == [b"\0 ", b"\0A", b"\0B"]
    assert [glyph.offset for glyph in page.glyphs] == [0, 2, 4]
    # Bir harf iki karakter taşıyabilir; bilinmeyen harf uydurulmaz.
    assert [glyph.text for glyph in page.glyphs] == [
        " ",
        "fi",
        Unresolved.UNKNOWN,
    ]
    assert page.glyphs[2].reasons == {EditabilityReason.UNKNOWN_CHARACTER}


def test_undefined_text_of_a_range_does_not_stop_the_page(read):
    """Aralığın metni bir koddan uzundur ve kodun son baytı taşar."""
    page = read(
        b"BT /F1 10 Tf <00000100> Tj ET",
        _two_byte_font(
            b"1 beginbfrange <0000> <01FF> <006600660069> endbfrange endcmap"
        ),
    )

    assert page.is_complete
    assert [glyph.text for glyph in page.glyphs] == ["ffi", Unresolved.UNKNOWN]


def test_array_letters_know_their_string_and_byte(read):
    page = read(b"BT /F1 10 Tf [-5 (A\\102) 3 () (\\(C)] TJ ET")

    assert [
        (glyph.text, glyph.element, glyph.offset) for glyph in page.glyphs
    ] == [("A", 1, 0), ("B", 1, 1), ("(", 4, 0), ("C", 4, 1)]


@pytest.mark.parametrize("mode", list(TextRenderingMode))
def test_only_filled_text_looks_like_ordinary_text(read, mode):
    [letter] = read(b"BT /F1 10 Tf %d Tr (A) Tj ET" % mode).glyphs
    is_ordinary = mode is TextRenderingMode.FILL

    assert letter.style.rendering_mode is mode
    assert (
        EditabilityReason.UNSUPPORTED_TEXT_MODE in letter.reasons
    ) is not is_ordinary


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"0 0 9 9 re W n BT /F1 1 Tf (A) Tj ET", [True]),
        (b"q 0 0 9 9 re W* n Q BT /F1 1 Tf (A) Tj ET", [False]),
        # Kırpma yazısı, metin nesnesi bitince geçerli olur (9.3.6).
        (
            b"BT /F1 1 Tf 7 Tr (A) Tj 0 Tr (B) Tj ET BT (C) Tj ET",
            [False, False, True],
        ),
        (b"BT /F1 1 Tf 7 Tr () Tj ET BT 0 Tr (C) Tj ET", [False]),
        (
            b"BT /Yok 1 Tf 7 Tr (A) Tj ET BT /F1 1 Tf 0 Tr (C) Tj ET",
            [True],
        ),
        (
            b"BT /F1 1 Tf (x) Tr (A) Tj ET BT 0 Tr (C) Tj ET",
            [True],
        ),
    ],
    ids=[
        "path",
        "restored",
        "text",
        "empty text",
        "unresolved text",
        "unreadable mode",
    ],
)
def test_clipping_is_noted(read, content, expected):
    page = read(content)

    assert [glyph.style.is_clipped for glyph in page.glyphs] == expected


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"", BLACK),
        (b"1 0 0 rg", RED),
        (b"0 1 1 0 k", Color(ColorSpace.CMYK, (0, 1, 1, 0))),
        (b"/DeviceRGB cs", Color(ColorSpace.RGB, (0, 0, 0))),
        (b"/DeviceCMYK cs", Color(ColorSpace.CMYK, (0, 0, 0, 1))),
        (b"/DeviceRGB cs 1 0 0 sc", RED),
        (b"/DeviceRGB cs 1 0 0 scn", RED),
        (b"/Named cs 1 0 0 scn", RED),
        (b"2 -1 0 rg", RED),
        (b"1 0 0 RG", BLACK),
        (b"/Spot cs 1 scn", Unresolved.UNSUPPORTED),
        (b"/Spot cs", Unresolved.UNSUPPORTED),
        (b"/Pattern cs /P1 scn", Unresolved.UNSUPPORTED),
        (b"/Spot cs 0 g", BLACK),
        (b"/Half gs", Unresolved.UNSUPPORTED),
        (b"/Half gs /Opaque gs", BLACK),
        (b"q /Half gs Q", BLACK),
        (b"/Mask gs", Unresolved.UNSUPPORTED),
        (b"/Multiply gs", Unresolved.UNSUPPORTED),
        (b"/HalfStroke gs", BLACK),
    ],
)
def test_fill_color_is_exact_or_unresolved(read, content, expected):
    def change(pdf):
        resources = pdf.pages[0].Resources
        resources.ColorSpace = Dictionary(
            Named=Name.DeviceRGB,
            Spot=Array(
                [Name.Separation, Name("/Altin"), Name.DeviceGray, 0]
            ),
        )
        resources.ExtGState = Dictionary(
            Half=Dictionary(ca=0.5),
            HalfStroke=Dictionary(CA=0.5),
            Opaque=Dictionary(ca=1, SMask=Name("/None"), BM=Name.Normal),
            Mask=Dictionary(SMask=Dictionary(S=Name.Alpha)),
            Multiply=Dictionary(BM=Name.Multiply),
        )

    page = read(content + b" BT /F1 10 Tf (A) Tj ET", change)

    assert page.glyphs[0].style.fill_color == expected
    assert page.is_complete


@pytest.mark.parametrize(
    ("content", "kind"),
    [
        (b"1 0 rg", ContentIssueKind.INVALID_OPERANDS),
        (b"(x) g", ContentIssueKind.INVALID_OPERANDS),
        (b"1 0 0 sc", ContentIssueKind.INVALID_OPERANDS),
        (b"/Yok cs", ContentIssueKind.MISSING_RESOURCE),
        (b"/Yok cs 1 sc", ContentIssueKind.MISSING_RESOURCE),
        (b"/Yok gs", ContentIssueKind.MISSING_RESOURCE),
    ],
)
def test_unreadable_color_is_never_the_previous_one(read, content, kind):
    page = read(content + b" BT /F1 10 Tf (A) Tj ET")

    assert isinstance(page.glyphs[0].style.fill_color, Unresolved)
    assert issue_counts(page) == {kind: 1}


def test_redirected_device_color_is_not_exact(read):
    def change(pdf):
        pdf.pages[0].Resources.ColorSpace = Dictionary(
            DefaultRGB=Array([Name.CalRGB, Dictionary(WhitePoint=[1, 1, 1])])
        )

    first, second = read(
        b"BT /F1 10 Tf 1 0 0 rg (A) Tj 0 g (B) Tj ET", change
    ).glyphs

    assert first.style.fill_color is Unresolved.UNSUPPORTED
    assert second.style.fill_color == BLACK


def test_initial_black_may_be_redirected_too(read):
    def change(pdf):
        pdf.pages[0].Resources.ColorSpace = Dictionary(
            DefaultGray=Array([Name.CalGray, Dictionary(WhitePoint=[1, 1, 1])])
        )

    [letter] = read(b"BT /F1 10 Tf (A) Tj ET", change).glyphs

    assert letter.style.fill_color is Unresolved.UNSUPPORTED
    assert letter.style.stroke_color is Unresolved.UNSUPPORTED


@pytest.mark.parametrize("font", [[12, 12], [None, 12], [True, 12], [], 5])
def test_graphics_state_with_an_unusable_font_loses_the_font(read, font):
    def change(pdf):
        pdf.pages[0].Resources.ExtGState = Dictionary(GS=Dictionary(Font=font))

    page = read(b"BT /F1 10 Tf /GS gs (A) Tj ET", change)

    assert not page.glyphs
    assert len(page.unresolved_text) == 1
    assert issue_counts(page) == {ContentIssueKind.INVALID_OPERANDS: 1}


def test_unreadable_graphics_state_name_loses_the_font(read):
    """Seçilen durum fontu da değiştirmiş olabilir."""
    page = read(b"BT /F1 10 Tf 5 /GS gs (A) Tj ET")

    assert not page.glyphs
    assert len(page.unresolved_text) == 1
    assert issue_counts(page) == {ContentIssueKind.INVALID_OPERANDS: 1}


def test_font_from_a_graphics_state_is_not_given_a_name(read):
    def change(pdf):
        resources = pdf.pages[0].Resources
        resources.ExtGState = Dictionary(
            G1=Dictionary(Font=Array([resources.Font.F1, 20]))
        )

    page = read(b"/G1 gs BT (AB) Tj ET", change)

    assert origins(page) == [(0, 0), (10, 0)]
    assert page.glyphs[0].style.font is Unresolved.UNSUPPORTED
    assert page.glyphs[0].reasons == {EditabilityReason.UNSUPPORTED_FONT}


def _missing_width(pdf):
    pdf.pages[0].Resources.Font.F2 = simple_font(
        **{"/FirstChar": 65, "/Widths": Array([500])}
    )


def _vertical(pdf):
    pdf.pages[0].Resources.Font.F2 = Dictionary(
        Type=Name.Font, Subtype=Name.Type0, Encoding=Name("/Identity-V")
    )


@pytest.mark.parametrize(
    ("command", "reason", "change"),
    [
        (b"/Yok 10 Tf (A) Tj", EditabilityReason.UNSUPPORTED_FONT, None),
        (
            b"/F2 10 Tf (AB) Tj",
            EditabilityReason.UNSUPPORTED_FONT,
            _missing_width,
        ),
        (
            b"/F2 10 Tf <0041> Tj",
            EditabilityReason.UNSUPPORTED_WRITING_MODE,
            _vertical,
        ),
        (b"(A) Tc (A) Tj", EditabilityReason.DAMAGED_CONTENT, None),
        (b"9 Tr (A) Tj", EditabilityReason.DAMAGED_CONTENT, None),
        (b"5 Tj", EditabilityReason.DAMAGED_CONTENT, None),
        (b"[(A) /B] TJ", EditabilityReason.DAMAGED_CONTENT, None),
        (b"1 0 0 1 0 Tm (A) Tj", EditabilityReason.INVALID_GEOMETRY, None),
        (b"1 0 0 cm (A) Tj", EditabilityReason.INVALID_GEOMETRY, None),
    ],
    ids=[
        "missing font",
        "missing width",
        "vertical font",
        "spacing",
        "mode",
        "operand",
        "array item",
        "text matrix",
        "page matrix",
    ],
)
def test_unplaceable_text_is_stated_and_does_not_shift_the_rest(
    read, command, reason, change
):
    """Çözülemeyen yazıdan sonra aynı satırdaki yazının yeri de
    bilinemez; yeni bir konumla ve durumla okuma sürer."""
    page = read(
        b"q BT /F1 10 Tf 0 0 Td " + command + b" ET Q "
        b"BT /F1 10 Tf 7 7 Td (AB) Tj ET",
        change,
    )

    [text] = page.unresolved_text

    assert reason in text.reasons
    assert origins(page) == [(7, 7), (12, 7)]


def test_adjustment_without_a_usable_font_does_not_stop_the_page(read):
    page = read(
        b"BT /Yok 10 Tf 10 50 Td [-250] TJ /F1 10 Tf (A) Tj ET"
    )

    assert texts(page) == "A"
    assert origins(page) == [(12.5, 50)]
    assert page.unresolved_text == ()


def test_text_after_an_unplaceable_command_waits_for_a_new_position(read):
    page = read(
        b"BT /F1 10 Tf 10 50 Td (A) Tj /Yok 10 Tf (B) Tj "
        b"/F1 10 Tf (C) Tj 0 -10 Td (D) Tj ET"
    )

    assert texts(page) == "AD"
    assert origins(page) == [(10, 50), (10, 40)]
    assert [set(text.reasons) for text in page.unresolved_text] == [
        {EditabilityReason.UNSUPPORTED_FONT},
        {EditabilityReason.INVALID_GEOMETRY},
    ]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"Q BT /F1 1 Tf (A) Tj ET", 1),
        (b"BT BT /F1 1 Tf (A) Tj ET", 1),
        (b"BT /F1 1 Tf (A) Tj ET ET", 1),
        (b"BT /F1 1 Tf (A) Tj ET (B) Tj", 1),
        (b"BT /F1 1 Tf (A) Tj ET 1 1 Td", 1),
        (b"BT /F1 1 Tf (A) Tj q ET", 1),
    ],
    ids=["Q", "BT", "ET", "Tj outside", "Td outside", "q inside"],
)
def test_unbalanced_structure_is_reported(read, content, expected):
    page = read(content)

    assert issue_counts(page) == {ContentIssueKind.UNBALANCED_STATE: expected}
    assert texts(page) == "A"


def test_position_after_restoring_inside_a_text_object_is_unknown(read):
    page = read(
        b"BT /F1 10 Tf (A) Tj q 5 5 Td Q (B) Tj 1 0 0 1 9 9 Tm (C) Tj ET"
    )

    assert texts(page) == "AC"
    assert len(page.unresolved_text) == 1
    assert not page.is_complete


def test_unknown_operator_makes_later_text_doubtful(read):
    first, second = read(
        b"BT /F1 10 Tf (A) Tj 1 2 XX (B) Tj ET"
    ).glyphs

    assert not first.reasons
    assert second.reasons == {EditabilityReason.DAMAGED_CONTENT}


def test_unknown_operator_is_ignored_only_where_allowed(read):
    content = b"BT /F1 10 Tf BX BX XX EX YY EX (A) Tj ET"
    page = read(content)

    assert page.is_complete
    assert not page.glyphs[0].reasons

    page = read(content + b" ZZ ZZ")

    assert issue_counts(page) == {ContentIssueKind.UNKNOWN_OPERATOR: 2}


@pytest.mark.parametrize(
    "content",
    [
        b"0 0 0 0 5 5 Tm (A) Tj",
        b"0 Tz (A) Tj",
        b"/F1 0 Tf (A) Tj",
    ],
)
def test_text_without_area_has_no_usable_geometry(read, content):
    [letter] = read(b"BT /F1 10 Tf " + content + b" ET").glyphs

    assert EditabilityReason.INVALID_GEOMETRY in letter.reasons
