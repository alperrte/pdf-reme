"""Kodlardan metin ve genişlik (ISO 32000-1, 9.6.6, 9.7.4 ve 9.10.3)."""

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, String

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.text import Unresolved
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimitError,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.fonts.font_reader import Font, read_font

UNKNOWN = Unresolved.UNKNOWN
CLEAN = frozenset()
UNKNOWN_CHARACTER = frozenset({EditabilityReason.UNKNOWN_CHARACTER})
CONFLICTING = frozenset({EditabilityReason.CONFLICTING_UNICODE})
UNSUPPORTED = EditabilityReason.UNSUPPORTED_FONT
# `/Flags` bitleri (Tablo 123).
SYMBOLIC, NONSYMBOLIC = 4, 32


class Cancelled(Exception):
    pass


@pytest.fixture
def pdf():
    with pikepdf.new() as document:
        yield document


def budget(check=lambda: None, **limits):
    return ContentBudget(ContentLimits(**limits), check)


def simple(subtype=Name.Type1, **entries):
    return Dictionary(Type=Name.Font, Subtype=subtype, **entries)


def measured(subtype=Name.Type1, **entries):
    """65-67 kodlarının genişliği yazılı font."""
    return simple(subtype, FirstChar=65, Widths=Array([500, 600, 700]), **entries)


def embedded(subtype=Name.Type1, **entries):
    """Font dosyası okunmaz; yalnızca varlığı önemlidir."""
    descriptor = Dictionary(Flags=NONSYMBOLIC, FontFile=Dictionary())

    return measured(subtype, FontDescriptor=descriptor, **entries)


def encoding(*differences, **entries):
    if differences:
        entries["Differences"] = Array(list(differences))

    return Dictionary(Type=Name.Encoding, **entries)


def composite(descendant=None, cmap="/Identity-H", **entries):
    return Dictionary(
        Type=Name.Font,
        Subtype=Name.Type0,
        Encoding=Name(cmap),
        DescendantFonts=Array([Dictionary() if descendant is None else descendant]),
        **entries,
    )


def type3(matrix=(0.01, 0, 0, 0.01, 0, 0), **entries):
    return simple(
        Name.Type3,
        FontMatrix=Array(list(matrix)),
        FontBBox=Array([0, -20, 50, 80]),
        FirstChar=65,
        Widths=Array([50]),
        **entries,
    )


def to_unicode(pdf, *pairs):
    lines = "".join(f"<{code}> <{text}>\n" for code, text in pairs)

    return pdf.make_stream(
        f"{len(pairs)} beginbfchar\n{lines}endbfchar endcmap".encode()
    )


def open_font(font):
    result = read_font(font, budget())

    assert isinstance(result, Font)

    return result


def characters(font, data):
    return list(open_font(font).characters(data))


def texts(font, data):
    return [character.text for character in characters(font, data)]


def widths(font, data):
    return [character.width for character in characters(font, data)]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("/Helvetica", [0.667, 0.556, 0.222, 0.278]),
        ("/Helvetica-Oblique", [0.667, 0.556, 0.222, 0.278]),
        ("/Courier", [0.6, 0.6, 0.6, 0.6]),
        ("/Courier-BoldOblique", [0.6, 0.6, 0.6, 0.6]),
        ("/Times-Roman", [0.722, 0.444, 0.278, 0.25]),
    ],
)
def test_standard_font_without_widths_uses_the_adobe_metrics(name, expected):
    result = characters(simple(BaseFont=Name(name)), b"Aai ")

    assert [c.text for c in result] == ["A", "a", "i", " "]
    assert [c.width for c in result] == expected
    assert [c.reasons for c in result] == [CLEAN] * 4


@pytest.mark.parametrize(
    ("value", "text", "width"),
    [(None, "’", 0.222), (Name.WinAnsiEncoding, "'", 0.191)],
    ids=["standard", "WinAnsi"],
)
def test_width_of_a_standard_font_follows_its_encoding(value, text, width):
    font = simple(BaseFont=Name.Helvetica)

    if value is not None:
        font.Encoding = value

    result = characters(font, b"'")

    assert [(c.text, c.width) for c in result] == [(text, width)]


def test_undefined_code_of_a_standard_font_has_no_width():
    result = characters(simple(BaseFont=Name.Helvetica), b"\x80")

    assert [(c.text, c.width) for c in result] == [(UNKNOWN, None)]
    assert result[0].reasons == UNKNOWN_CHARACTER


@pytest.mark.parametrize(
    "name",
    [
        "/Times-Italic",
        "/Times-BoldItalic",
        "/Symbol",
        "/ZapfDingbats",
        "/Arial",
    ],
)
def test_font_without_any_widths_is_refused(name):
    assert read_font(simple(BaseFont=Name(name)), budget()) is UNSUPPORTED


def test_widths_start_at_the_first_character_code():
    assert widths(measured(), b"@ABCD") == [None, 0.5, 0.6, 0.7, None]


def test_missing_width_covers_the_codes_outside_the_array():
    font = measured(FontDescriptor=Dictionary(MissingWidth=250))

    assert widths(font, b"\x00@ACD\xff") == [0.25, 0.25, 0.5, 0.7, 0.25, 0.25]


@pytest.mark.parametrize(
    "descriptor",
    [Dictionary(), Dictionary(MissingWidth=250)],
    ids=["no missing width", "missing width"],
)
@pytest.mark.parametrize("value", [Name.X, String("500")], ids=["name", "string"])
def test_width_that_is_not_a_number_is_unknown(descriptor, value):
    font = simple(
        FirstChar=65,
        Widths=Array([500, value, 700]),
        FontDescriptor=descriptor,
    )

    assert widths(font, b"ABC") == [0.5, None, 0.7]


def test_written_widths_replace_the_standard_metrics():
    font = measured(BaseFont=Name.Helvetica)

    assert widths(font, b"ABCD") == [0.5, 0.6, 0.7, None]


@pytest.mark.parametrize(
    ("name", "code", "text"),
    [
        ("/WinAnsiEncoding", b"\x80", "€"),
        ("/MacRomanEncoding", b"\x80", "Ä"),
        ("/StandardEncoding", b"\x60", "‘"),
    ],
)
def test_named_encoding_gives_the_text(name, code, text):
    assert texts(embedded(Encoding=Name(name)), code) == [text]


def test_unsupported_named_encoding_leaves_the_text_unknown():
    font = measured(Encoding=Name.MacExpertEncoding)

    assert texts(font, b"A") == [UNKNOWN]


def test_differences_change_the_text_from_their_code_on():
    value = encoding(65, Name.Gbreve, Name.dotlessi, 97, Name.uni0130, Name.f_i)
    font = measured(Encoding=value)

    assert texts(font, b"ABCab") == ["Ğ", "ı", "C", "İ", "fi"]


def test_differences_are_applied_over_the_base_encoding():
    value = encoding(65, Name.Scedilla, BaseEncoding=Name.MacRomanEncoding)

    assert texts(embedded(Encoding=value), b"A\x80") == ["Ş", "Ä"]


def test_unknown_difference_name_removes_the_base_meaning():
    font = measured(Encoding=encoding(65, Name.g42))
    result = characters(font, b"AB")

    assert [c.text for c in result] == [UNKNOWN, "B"]
    assert [c.reasons for c in result] == [UNKNOWN_CHARACTER, CLEAN]
    assert [c.width for c in result] == [0.5, 0.6]


def test_width_of_a_standard_font_follows_the_differences():
    font = simple(BaseFont=Name.Helvetica, Encoding=encoding(65, Name.i, Name.g42))

    assert widths(font, b"ABC") == [0.222, None, 0.722]


def test_font_that_is_not_embedded_starts_from_the_standard_encoding():
    value = encoding(65, Name.Gbreve)

    assert texts(measured(Encoding=value), b"A'") == ["Ğ", "’"]
    assert texts(measured(), b"A'") == ["A", "’"]


@pytest.mark.parametrize("key", ["/FontFile", "/FontFile2", "/FontFile3"])
def test_embedded_font_without_encoding_has_widths_but_no_text(key):
    descriptor = Dictionary(Flags=NONSYMBOLIC)
    descriptor[key] = Dictionary()
    result = characters(measured(FontDescriptor=descriptor), b"AB")

    assert [c.text for c in result] == [UNKNOWN] * 2
    assert [c.reasons for c in result] == [UNKNOWN_CHARACTER] * 2
    assert [c.width for c in result] == [0.5, 0.6]


def test_embedded_font_knows_only_the_codes_of_its_differences():
    font = embedded(Encoding=encoding(65, Name.A))

    assert texts(font, b"AB") == ["A", UNKNOWN]


def test_symbolic_font_without_encoding_has_no_text():
    font = measured(FontDescriptor=Dictionary(Flags=SYMBOLIC))

    assert texts(font, b"AB") == [UNKNOWN] * 2


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        # MacRoman'da boş kalan 0xC6, standart kodlamada brevedir.
        (Name.MacRomanEncoding, ["Ä", "˘", "’"]),
        (None, [UNKNOWN, "˘", "’"]),
    ],
    ids=["MacRoman base", "no base"],
)
def test_nonsymbolic_true_type_is_filled_from_the_standard_encoding(base, expected):
    value = encoding() if base is None else encoding(BaseEncoding=base)
    code = b"\x80\xc6'" if base is None else b"\x80\xc6\xd5"
    font = embedded(Name.TrueType, Encoding=value)

    assert texts(font, code) == expected


def test_symbolic_true_type_ignores_the_encoding_dictionary():
    value = encoding(65, Name.B, BaseEncoding=Name.WinAnsiEncoding)
    font = measured(
        Name.TrueType,
        FontDescriptor=Dictionary(Flags=SYMBOLIC),
        Encoding=value,
    )

    assert texts(font, b"AB") == [UNKNOWN] * 2


@pytest.mark.parametrize(
    "name", ["/Symbol", "/ZapfDingbats", "/ABCDEF+Symbol"]
)
@pytest.mark.parametrize(
    "value",
    [
        None,
        Name.WinAnsiEncoding,
        Name.StandardEncoding,
        encoding(),
        encoding(BaseEncoding=Name.WinAnsiEncoding),
    ],
    ids=["no encoding", "WinAnsi", "standard", "empty dictionary", "base"],
)
def test_pictorial_font_does_not_yield_letters(name, value):
    font = measured(BaseFont=Name(name))

    if value is not None:
        font.Encoding = value

    assert texts(font, b"AB") == [UNKNOWN] * 2


def test_unicode_map_supplies_the_text_the_encoding_lacks(pdf):
    font = embedded(ToUnicode=to_unicode(pdf, ("41", "0130")))
    result = characters(font, b"AB")

    assert [c.text for c in result] == ["İ", UNKNOWN]
    assert [c.reasons for c in result] == [CLEAN, UNKNOWN_CHARACTER]


@pytest.mark.parametrize(
    ("code", "target", "text"),
    [
        (b"A", ("41", "0041"), "A"),
        (b"\xae", ("AE", "00660069"), "fi"),
        (b"\xae", ("AE", "FB01"), "ﬁ"),
    ],
    ids=["same", "ligature as two letters", "ligature character"],
)
def test_two_spellings_of_a_character_do_not_conflict(pdf, code, target, text):
    result = characters(measured(ToUnicode=to_unicode(pdf, target)), code)

    assert [(c.text, c.reasons) for c in result] == [(text, CLEAN)]


def test_unicode_map_that_contradicts_the_encoding_leaves_text_unknown(pdf):
    font = measured(ToUnicode=to_unicode(pdf, ("41", "0042")))
    result = characters(font, b"A")

    assert [(c.text, c.reasons) for c in result] == [(UNKNOWN, CONFLICTING)]
    assert [c.width for c in result] == [0.5]


@pytest.mark.parametrize(
    "target",
    ["0000", "E041", "FFFD", "000A"],
    ids=["control", "private use", "replacement", "line end"],
)
def test_encoding_does_not_correct_what_the_unicode_map_says(pdf, target):
    font = measured(ToUnicode=to_unicode(pdf, ("41", target)))
    result = characters(font, b"A")

    assert [(c.text, c.reasons) for c in result] == [
        (UNKNOWN, UNKNOWN_CHARACTER)
    ]


@pytest.mark.parametrize("target", ["0009", "000A", "000D", "0020"])
def test_space_may_be_mapped_to_another_white_space(pdf, target):
    font = measured(ToUnicode=to_unicode(pdf, ("20", target)))
    result = characters(font, b" ")

    assert [(c.text, c.reasons) for c in result] == [(" ", CLEAN)]


def test_space_that_does_not_break_keeps_its_own_character(pdf):
    font = measured(ToUnicode=to_unicode(pdf, ("20", "00A0")))

    assert [c.text for c in characters(font, b" ")] == ["\u00a0"]


def test_encoding_supplies_the_code_the_unicode_map_lacks(pdf):
    font = measured(ToUnicode=to_unicode(pdf, ("41", "0041")))
    result = characters(font, b"AB")

    assert [(c.text, c.reasons) for c in result] == [("A", CLEAN), ("B", CLEAN)]


@pytest.mark.parametrize(
    "data",
    [
        b"1 beginbfchar <41> <0041>",
        b"1 beginbfchar <41> <0041> endbfchar",
        b"",
        b"2 beginbfchar <41> <0041> endbfchar endcmap",
        b"1 beginbfrange <41> <43> [<0041> <0042>] endbfrange endcmap",
        b"1 beginbfrange <43> <41> <0041> endbfrange endcmap",
    ],
    ids=[
        "cut in a block",
        "cut after a block",
        "empty",
        "missing entry",
        "short array",
        "reversed range",
    ],
)
def test_encoding_does_not_stand_in_for_a_damaged_unicode_map(pdf, data):
    """Tablo, kodlamanın dediğinden başkasını söylüyor olabilir."""
    result = characters(measured(ToUnicode=pdf.make_stream(data)), b"AC")

    assert [(c.text, c.reasons) for c in result] == [
        (UNKNOWN, UNKNOWN_CHARACTER | {UNSUPPORTED})
    ] * 2
    assert [c.width for c in result] == [0.5, 0.7]


def test_encoding_does_not_stand_in_for_an_unsupported_unicode_map(pdf):
    inherited = pdf.make_stream(
        b"/Other usecmap 1 beginbfchar <41> <0041> endbfchar endcmap"
    )

    for value in (inherited, Name("/Identity-H")):
        result = characters(measured(ToUnicode=value), b"AB")

        assert [(c.text, c.reasons) for c in result] == [
            (Unresolved.UNSUPPORTED, {UNSUPPORTED})
        ] * 2
        assert [c.width for c in result] == [0.5, 0.6]


def test_code_of_another_length_does_not_belong_to_a_composite_font(pdf):
    font = composite(
        ToUnicode=to_unicode(pdf, ("41", "0041"), ("0042", "0042"))
    )

    assert texts(font, b"\x00A\x00B") == [UNKNOWN, "B"]


def test_composite_font_reads_both_forms_of_its_widths():
    descendant = Dictionary(W=Array([1, Array([500, 600]), 10, 12, 700]), DW=400)
    data = b"".join(code.to_bytes(2, "big") for code in (0, 1, 2, 3, 9, 10, 12, 13))

    assert widths(composite(descendant), data) == [
        0.4, 0.5, 0.6, 0.4, 0.4, 0.7, 0.7, 0.4,
    ]  # fmt: skip


def test_width_ranges_may_come_in_any_order():
    descendant = Dictionary(W=Array([20, 21, 200, 10, 11, 100]))

    assert widths(composite(descendant), b"\x00\x0a\x00\x15") == [0.1, 0.2]


def test_code_with_two_different_widths_has_none():
    singles = [1, Array([500, 600]), 1, Array([500]), 5, Array([1]), 5, Array([2])]
    descendant = Dictionary(W=Array([*singles, 2, 3, 700]))

    assert widths(composite(descendant), b"\0\1\0\2\0\3\0\5") == [
        *(0.5, None),
        *(0.7, None),
    ]


def test_overlapping_width_ranges_are_refused():
    descendant = Dictionary(W=Array([0, 100, 500, 10, 20, 600]))

    assert read_font(composite(descendant), budget()) is UNSUPPORTED


def test_composite_font_without_widths_uses_the_default_of_the_standard():
    assert widths(composite(), b"\x00\x01\xff\xff") == [1.0, 1.0]


def test_composite_width_that_is_not_a_number_is_unknown():
    descendant = Dictionary(W=Array([1, Array([Name.X, 600])]))

    assert widths(composite(descendant), b"\x00\x01\x00\x02") == [None, 0.6]


def test_composite_font_takes_its_text_from_the_unicode_map(pdf):
    font = composite(ToUnicode=to_unicode(pdf, ("0041", "011E")))
    result = characters(font, b"\x00A\x00B")

    assert [c.code for c in result] == [b"\x00A", b"\x00B"]
    assert [c.text for c in result] == ["Ğ", UNKNOWN]
    assert [c.reasons for c in result] == [CLEAN, UNKNOWN_CHARACTER]


@pytest.mark.parametrize("data", [b"\x00", b"\x00A\x00"])
def test_text_that_splits_a_two_byte_code_has_no_characters(data):
    assert open_font(composite()).characters(data) is None


@pytest.mark.parametrize(
    ("font", "data", "expected"),
    [
        (measured(), b" A", [True, False]),
        (composite(), b"\x00\x20\x20\x20", [False, False]),
    ],
    ids=["one byte", "two bytes"],
)
def test_only_the_one_byte_space_is_a_word_space(font, data, expected):
    result = characters(font, data)

    assert [c.is_word_space for c in result] == expected


@pytest.mark.parametrize(
    ("cmap", "reason"),
    [
        ("/Identity-V", EditabilityReason.UNSUPPORTED_WRITING_MODE),
        ("/90ms-RKSJ-H", UNSUPPORTED),
        ("/UniGB-UCS2-H", UNSUPPORTED),
    ],
)
def test_other_cmaps_are_refused_with_their_reason(cmap, reason):
    assert read_font(composite(cmap=cmap), budget()) is reason


def test_type3_widths_and_height_are_scaled_by_the_font_matrix():
    font = open_font(type3(Encoding=encoding(65, Name.A)))
    result = list(font.characters(b"AB"))

    assert [c.text for c in result] == ["A", UNKNOWN]
    assert [c.width for c in result] == [pytest.approx(0.5), None]
    assert (font.ascent, font.descent) == pytest.approx((0.8, -0.2))
    assert result[0].reasons == {UNSUPPORTED}


def test_type3_drawn_upside_down_keeps_its_top_above_its_bottom():
    font = type3((0.01, 0, 0, -0.01, 0, 0))
    font.FontBBox = Array([0, -80, 50, 20])
    result = open_font(font)

    assert (result.ascent, result.descent) == pytest.approx((0.8, -0.2))


def test_type3_with_an_empty_box_has_the_usual_height():
    font = type3()
    font.FontBBox = Array([0, 0, 0, 0])
    result = open_font(font)

    assert result.descent < 0 < result.ascent


def test_type3_encoding_has_no_implicit_base():
    assert texts(type3(), b"A") == [UNKNOWN]


@pytest.mark.parametrize(
    "matrix",
    [(0, 0.001, -0.001, 0, 0, 0), (0.001, 0, 0.0003, 0.001, 0, 0)],
    ids=["rotated", "skewed"],
)
def test_type3_with_a_turned_glyph_space_is_refused(matrix):
    assert read_font(type3(matrix), budget()) is UNSUPPORTED


def test_type3_never_takes_standard_metrics():
    font = simple(
        Name.Type3,
        BaseFont=Name.Helvetica,
        FontMatrix=Array([0.001, 0, 0, 0.001, 0, 0]),
        FontBBox=Array([0, 0, 500, 700]),
    )

    assert read_font(font, budget()) is UNSUPPORTED


@pytest.mark.parametrize(
    "build",
    [
        lambda descriptor: measured(FontDescriptor=descriptor),
        lambda descriptor: composite(Dictionary(FontDescriptor=descriptor)),
    ],
    ids=["simple", "composite"],
)
@pytest.mark.parametrize(
    ("entries", "extents"),
    [
        ({"Ascent": 800, "Descent": -200}, (0.8, -0.2)),
        ({"Ascent": 800, "Descent": 200}, (0.8, -0.2)),
        ({}, (0.75, -0.25)),
        ({"Ascent": 0, "Descent": -200}, (0.75, -0.25)),
        ({"Ascent": -800, "Descent": -200}, (0.75, -0.25)),
        ({"Ascent": 5000, "Descent": -200}, (0.75, -0.25)),
        ({"Ascent": 800, "Descent": -5000}, (0.75, -0.25)),
        ({"Ascent": Name.X, "Descent": -200}, (0.75, -0.25)),
    ],
    ids=[
        "as written",
        "unsigned descent",
        "missing",
        "zero ascent",
        "negative ascent",
        "huge ascent",
        "huge descent",
        "name",
    ],
)
def test_height_comes_from_the_descriptor_unless_it_is_nonsense(
    build, entries, extents
):
    descriptor = Dictionary({f"/{key}": value for key, value in entries.items()})
    font = open_font(build(descriptor))

    assert (font.ascent, font.descent) == extents


@pytest.mark.parametrize(
    "font",
    [
        Dictionary(),
        simple(Name.Foo),
        Array([1]),
        Name.Font,
        Dictionary(Subtype=Name.Type0, Encoding=Name("/Identity-H")),
        Dictionary(
            Subtype=Name.Type0,
            Encoding=Name("/Identity-H"),
            DescendantFonts=Array([]),
        ),
        Dictionary(
            Subtype=Name.Type0,
            Encoding=Name("/Identity-H"),
            DescendantFonts=5,
        ),
        composite(5),
        composite(Dictionary(W=5)),
        composite(Dictionary(W=Array([1]))),
        composite(Dictionary(W=Array([Name.X, 2, 500]))),
        simple(Widths=5),
        simple(Widths=Name.X),
        measured(FontDescriptor=5),
        simple(FirstChar=Name.X, Widths=Array([500])),
        measured(FontDescriptor=Dictionary(Flags=Name.X)),
        measured(Encoding=5),
        measured(Encoding=Dictionary(Differences=5)),
        measured(Encoding=encoding(String("A"))),
        simple(Name.Type3, Widths=Array([500])),
        type3((1, 0)),
    ],
    ids=[
        "empty",
        "unknown subtype",
        "array",
        "name",
        "no descendants",
        "empty descendants",
        "descendants not an array",
        "descendant not a dictionary",
        "composite widths not an array",
        "composite widths cut short",
        "composite widths without a code",
        "widths a number",
        "widths a name",
        "descriptor not a dictionary",
        "first character not a number",
        "flags not a number",
        "encoding a number",
        "differences not an array",
        "differences with a string",
        "type3 without matrix",
        "type3 short matrix",
    ],
)
def test_damaged_font_gives_a_reason_instead_of_an_error(font):
    assert read_font(font, budget()) is UNSUPPORTED


def test_font_that_contains_itself_gives_a_reason(pdf):
    cycle = pdf.make_indirect(Array([]))
    cycle.append(cycle)

    result = read_font(composite(Dictionary(W=cycle)), budget())

    assert result is UNSUPPORTED


@pytest.mark.parametrize(
    "build",
    [
        lambda pdf: measured(),
        lambda pdf: simple(
            BaseFont=Name.Helvetica,
            Encoding=encoding(65, Name.A, Name.B, Name.C),
        ),
        lambda pdf: composite(Dictionary(W=Array([1, Array([5, 5, 5])]))),
        lambda pdf: composite(Dictionary(W=Array([1, 2, 5, 3, 4, 5, 6, 7, 5]))),
        lambda pdf: composite(
            ToUnicode=to_unicode(
                pdf, ("0001", "0041"), ("0002", "0042"), ("0003", "0043")
            )
        ),
    ],
    ids=[
        "widths",
        "differences",
        "composite width list",
        "composite width ranges",
        "unicode map",
    ],
)
def test_too_large_font_table_stops_the_reading(pdf, build):
    font = build(pdf)
    enough = budget()

    assert isinstance(read_font(font, enough), Font)
    spent = enough.limits.font_entries - enough.remaining("font_entries")
    assert spent >= 3

    with pytest.raises(ContentLimitError):
        read_font(font, budget(font_entries=spent - 1))


def test_too_large_unicode_map_stream_stops_the_reading(pdf):
    font = measured(ToUnicode=pdf.make_stream(b" " * 2000))

    with pytest.raises(ContentLimitError):
        read_font(font, budget(font_map_bytes=1000))


@pytest.mark.parametrize(
    "build",
    [
        lambda pdf: measured(),
        lambda pdf: simple(BaseFont=Name.Helvetica, Encoding=encoding(65, Name.A)),
        lambda pdf: composite(Dictionary(W=Array([1, 2, 500]))),
        lambda pdf: simple(
            BaseFont=Name.Helvetica,
            ToUnicode=to_unicode(pdf, ("41", "0041")),
        ),
    ],
    ids=["widths", "differences", "composite widths", "unicode map"],
)
def test_cancellation_is_not_taken_for_a_damaged_font(pdf, build):
    def cancel():
        raise Cancelled

    with pytest.raises(Cancelled):
        read_font(build(pdf), budget(cancel))
