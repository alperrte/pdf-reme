"""`/ToUnicode` tablosu (ISO 32000-1, 9.10.3)."""

import zlib

import pikepdf
import pytest
from pikepdf import Name

from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimitError,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.fonts.unicode_map import read_unicode_map

# 9.10.3, EXAMPLE 2.
ISO_EXAMPLE = b"""/CIDInit /ProcSet findresource begin
12 dict begin
begincmap
/CIDSystemInfo
<< /Registry (Adobe)
/Ordering (UCS)
/Supplement 0
>> def
/CMapName /Adobe-Identity-UCS def
/CMapType 2 def
1 begincodespacerange
<0000> <FFFF>
endcodespacerange
2 beginbfrange
<0000> <005E> <0020>
<005F> <0061> [<00660066> <00660069> <00660066006C>]
endbfrange
1 beginbfchar
<3A51> <D840DC3E>
endbfchar
endcmap
CMapName currentdict /CMap defineresource pop
end
end
"""
GOOD_BLOCK = b"1 beginbfchar <01> <0041> endbfchar\n"


class Cancelled(Exception):
    pass


@pytest.fixture
def pdf():
    with pikepdf.new() as document:
        yield document


def budget(check=lambda: None, **limits):
    return ContentBudget(ContentLimits(**limits), check)


def read(pdf, data):
    return read_unicode_map(pdf.make_stream(data), budget())


def pairs(count):
    lines = b"".join(b"<%02X> <0041>\n" % code for code in range(count))

    return b"%d beginbfchar\n%sendbfchar\n" % (count, lines)


def texts(unicode_map, *codes):
    return [unicode_map.text(code) for code in codes]


def test_example_of_the_standard_is_read(pdf):
    result = read(pdf, ISO_EXAMPLE)

    assert texts(result, 0x00, 0x21, 0x5E) == [" ", "A", "~"]
    assert texts(result, 0x5F, 0x60, 0x61) == ["ff", "fi", "ffl"]
    assert texts(result, 0x3A51, 0x62, 0x3A52) == ["\U0002003e", None, None]


OLD_HEADER = (
    b"begincmap /CIDSystemInfo << /Registry (A+0) def /Ordering (T1UV) def"
    b" >> def "
)
CODE_SPACE = b"1 begincodespacerange <00> <ff> endcodespacerange "


def test_damaged_header_of_old_producers_is_skipped(pdf):
    assert read(pdf, OLD_HEADER + CODE_SPACE + GOOD_BLOCK).text(1) == "A"


@pytest.mark.parametrize(
    "header",
    [
        OLD_HEADER + b"1 beginbfchar <02> <0042> endbfchar ",
        OLD_HEADER + b"/Other usecmap ",
    ],
    ids=["entries", "inherited entries"],
)
def test_header_that_holds_entries_is_not_skipped(pdf, header):
    assert read(pdf, header + CODE_SPACE + GOOD_BLOCK) is None


def test_single_characters_are_mapped(pdf):
    result = read(
        pdf,
        b"4 beginbfchar <01> <0041> <02> <011F> <0003> <00660069>"
        b" <04> <D83DDE00> endbfchar",
    )

    assert texts(result, 1, 2, 3, 4) == ["A", "ğ", "fi", "\U0001f600"]
    assert texts(result, 0, 5) == [None, None]


def test_range_increments_the_last_character(pdf):
    result = read(
        pdf,
        b"2 beginbfrange <10> <12> <0041> <20> <21> <00660069> endbfrange",
    )

    assert texts(result, 0x10, 0x11, 0x12) == ["A", "B", "C"]
    assert texts(result, 0x20, 0x21) == ["fi", "fj"]
    assert texts(result, 0x0F, 0x13, 0x22, 0xFFFF) == [None] * 4


def test_array_range_gives_each_code_its_own_text(pdf):
    result = read(
        pdf,
        b"1 beginbfrange <05> <07> [<0130> <00660066> <D83DDE00>] endbfrange",
    )

    assert texts(result, 5, 6, 7) == ["İ", "ff", "\U0001f600"]
    assert texts(result, 4, 8) == [None, None]


def test_ranges_may_come_in_any_order_and_in_several_blocks(pdf):
    result = read(
        pdf,
        b"2 beginbfrange <30> <31> <0061> <10> <11> <0041> endbfrange\n"
        b"1 beginbfrange <20> <21> <0030> endbfrange",
    )

    assert texts(result, 0x10, 0x11, 0x20, 0x21) == ["A", "B", "0", "1"]
    assert texts(result, 0x30, 0x31, 0x12) == ["a", "b", None]


@pytest.mark.parametrize(
    "data",
    [
        b"2 beginbfrange <10> <14> <0041> <13> <16> <0061> endbfrange",
        b"2 beginbfrange <10> <14> <0041> <12> <13> <0061> endbfrange",
        b"2 beginbfchar <10> <0041> <10> <0042> endbfchar",
        (
            b"1 beginbfchar <12> <0041> endbfchar\n"
            b"1 beginbfrange <10> <14> <0041> endbfrange"
        ),
        (
            b"1 beginbfchar <10> <0041> endbfchar\n"
            b"1 beginbfrange <10> <11> [<0042> <0043>] endbfrange"
        ),
    ],
    ids=[
        "ranges",
        "range in a range",
        "characters",
        "character and range",
        "character and array",
    ],
)
def test_code_with_two_meanings_makes_the_map_unusable(pdf, data):
    assert read(pdf, data) is None


def test_repeated_equal_entries_are_not_a_contradiction(pdf):
    block = (
        b"1 beginbfrange <10> <14> <0041> endbfrange\n"
        b"2 beginbfchar <12> <0043> <20> <0061> endbfchar\n"
    )

    assert texts(read(pdf, block * 2), 0x12, 0x14, 0x20) == ["C", "E", "a"]


def test_wide_range_is_not_expanded(pdf):
    stream = pdf.make_stream(b"1 beginbfrange <0000> <FFFF> <4E00> endbfrange")
    result = read_unicode_map(stream, budget(font_entries=10))

    assert texts(result, 0, 1) == ["一", "丁"]


@pytest.mark.parametrize(
    "target",
    [b"<0000>", b"<E000>", b"<FFFD>", b"<0041000A>"],
    ids=["control", "private use", "replacement", "partly control"],
)
def test_target_that_is_not_text_is_unknown(pdf, target):
    result = read(pdf, b"1 beginbfchar <01> " + target + b" endbfchar")

    assert result.text(1) is None


@pytest.mark.parametrize(
    "first",
    [b"<D7FF>", b"<DBFFDFFF>"],
    ids=["into the surrogates", "past the last code point"],
)
def test_range_that_leaves_the_text_characters_is_unknown(pdf, first):
    result = read(pdf, b"1 beginbfrange <00> <01> " + first + b" endbfrange")

    assert result.text(1) is None


def test_surrogate_range_spoils_only_its_own_codes(pdf):
    result = read(
        pdf,
        b"2 beginbfrange <0000> <00FF> <0000> <D800> <D8FF> <D800> endbfrange",
    )

    assert texts(result, 0x41, 0xD800, 0xD8FF) == ["A", None, None]


def test_block_may_hold_the_hundred_entries_that_cmaps_allow(pdf):
    result = read(pdf, pairs(100))

    assert [result.text(code) for code in range(101)] == ["A"] * 100 + [None]


@pytest.mark.parametrize(
    "block",
    [
        b"1 beginbfchar <02> <0042>",
        b"1 beginbfchar <02> <00",
        b"1 beginbfrange <02> <03> [<0042> endbfrange",
        b"1 beginbfchar <02> <0042> <03> endbfchar",
        b"1 beginbfrange <02> <03> <0042> <04> endbfrange",
        b"1 beginbfchar <02> <42> endbfchar",
        b"1 beginbfchar <02> <004200> endbfchar",
        b"1 beginbfchar <02> <> endbfchar",
        b"1 beginbfchar <02> /B endbfchar",
        b"1 beginbfchar 2 <0042> endbfchar",
        b"1 beginbfchar <> <0042> endbfchar",
        b"1 beginbfrange <02> 3 <0042> endbfrange",
        b"1 beginbfrange <02> <03> 66 endbfrange",
        b"1 beginbfrange <02> <03> [<0042> 67] endbfrange",
    ],
    ids=[
        "block without its end",
        "unfinished string",
        "unfinished array",
        "odd operand count",
        "range with four operands",
        "one byte target",
        "three byte target",
        "empty target",
        "name target",
        "number code",
        "empty code",
        "number range end",
        "number range target",
        "number in array",
    ],
)
def test_partly_unreadable_map_is_not_used_at_all(pdf, block):
    assert read(pdf, GOOD_BLOCK + block) is None


def test_stream_cut_short_is_not_used(pdf):
    stream = pdf.make_stream(b"")
    stream.write(zlib.compress(pairs(100))[:-20], filter=Name.FlateDecode)

    assert read_unicode_map(stream, budget()) is None


def test_compressed_map_is_read(pdf):
    stream = pdf.make_stream(b"")
    stream.write(zlib.compress(GOOD_BLOCK), filter=Name.FlateDecode)

    assert read_unicode_map(stream, budget()).text(1) == "A"


@pytest.mark.parametrize(
    ("data", "limit"),
    [
        (pairs(20), 40),
        (
            b"1 beginbfrange <00> <13> [" + b"<0041>" * 20 + b"] endbfrange",
            20,
        ),
        (pairs(8) + pairs(8), 20),
        # İşlenenlerin sayısı bile sınırın üstünde.
        (pairs(20), 1),
    ],
    ids=["single characters", "array range", "several blocks", "one big block"],
)
def test_too_many_entries_stop_the_reading(pdf, data, limit):
    stream = pdf.make_stream(data)

    with pytest.raises(ContentLimitError):
        read_unicode_map(stream, budget(font_entries=limit))


@pytest.mark.parametrize("is_compressed", [False, True], ids=["plain", "flate"])
def test_too_large_stream_stops_the_reading(pdf, is_compressed):
    data = GOOD_BLOCK + b" " * 2000
    stream = pdf.make_stream(data)

    if is_compressed:
        stream.write(zlib.compress(data), filter=Name.FlateDecode)

    with pytest.raises(ContentLimitError):
        read_unicode_map(stream, budget(font_map_bytes=1000))


@pytest.mark.parametrize("limit", ["content_bytes", "instructions"])
def test_maps_share_the_limits_of_the_page(pdf, limit):
    """Aynı akışı kullanan çok sayıda font, onu her kez yeniden okutur."""
    stream = pdf.make_stream(b"q " * 100)
    shared = budget(**{limit: 250})

    with pytest.raises(ContentLimitError):
        for _ in range(3):
            read_unicode_map(stream, shared)


def test_cancellation_is_not_swallowed(pdf):
    def cancel():
        raise Cancelled

    with pytest.raises(Cancelled):
        read_unicode_map(pdf.make_stream(GOOD_BLOCK), budget(cancel))
