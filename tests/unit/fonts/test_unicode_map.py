"""`/ToUnicode` tablosu (ISO 32000-1, 9.10.3)."""

import zlib

import pikepdf
import pytest
from pikepdf import Array, Name

from pdf_reme.domain.document.text import Unresolved
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimitError,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.fonts.encodings import readable_text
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
END = b" endcmap"


class Cancelled(Exception):
    pass


@pytest.fixture
def pdf():
    with pikepdf.new() as document:
        yield document


def budget(check=lambda: None, **limits):
    return ContentBudget(ContentLimits(**limits), check)


def read(pdf, data, end=END):
    return read_unicode_map(pdf.make_stream(data + end), budget())


def pairs(count):
    lines = b"".join(b"<%02X> <0041>\n" % code for code in range(count))

    return b"%d beginbfchar\n%sendbfchar\n" % (count, lines)


def texts(unicode_map, *codes, length=1):
    """Kodların metni; tabloda olmayan veya metin olmayan için None."""
    found = [unicode_map.text(code.to_bytes(length)) for code in codes]

    return [None if text is None else readable_text(text) for text in found]


def test_example_of_the_standard_is_read(pdf):
    result = read(pdf, ISO_EXAMPLE, end=b"")

    assert texts(result, 0x00, 0x21, 0x5E, length=2) == [" ", "A", "~"]
    assert texts(result, 0x5F, 0x60, 0x61, length=2) == ["ff", "fi", "ffl"]
    assert texts(result, 0x3A51, 0x62, 0x3A52, length=2) == [
        "\U0002003e",
        None,
        None,
    ]


OLD_HEADER = (
    b"begincmap /CIDSystemInfo << /Registry (A+0) def /Ordering (T1UV) def"
    b" >> def "
)
CODE_SPACE = b"1 begincodespacerange <00> <ff> endcodespacerange "


def test_damaged_header_of_old_producers_is_skipped(pdf):
    result = read(pdf, OLD_HEADER + CODE_SPACE + GOOD_BLOCK)

    assert texts(result, 1) == ["A"]


@pytest.mark.parametrize(
    "header",
    [
        OLD_HEADER + b"1 beginbfchar <02> <0042> endbfchar ",
        OLD_HEADER + b"/Other usecmap ",
        OLD_HEADER + b"<02> <0042> endbfchar ",
    ],
    ids=["entries", "inherited entries", "entries without a begin"],
)
def test_header_that_holds_entries_is_not_skipped(pdf, header):
    result = read(pdf, header + CODE_SPACE + GOOD_BLOCK)

    assert result is Unresolved.UNKNOWN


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
    assert texts(result, 0x0F, 0x13, 0x22, 0xFF) == [None] * 4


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
    assert read(pdf, data) is Unresolved.UNKNOWN


def test_repeated_equal_entries_are_not_a_contradiction(pdf):
    block = (
        b"1 beginbfrange <10> <14> <0041> endbfrange\n"
        b"2 beginbfchar <12> <0043> <20> <0061> endbfchar\n"
    )

    assert texts(read(pdf, block * 2), 0x12, 0x14, 0x20) == ["C", "E", "a"]


def test_wide_range_is_not_expanded(pdf):
    stream = pdf.make_stream(b"1 beginbfrange <0000> <FFFF> <4E00> endbfrange" + END)
    result = read_unicode_map(stream, budget(font_entries=10))

    assert texts(result, 0, 1, length=2) == ["一", "丁"]


def test_last_byte_may_carry_into_the_rest_of_the_text(pdf):
    """Standart bunu yasaklar ama görüntüleyiciler aynı sonuca varır."""
    result = read(pdf, b"1 beginbfrange <41> <50> <00F8> endbfrange")

    assert texts(result, 0x48, 0x49, 0x50) == ["ÿ", "Ā", "ć"]


def test_map_of_every_code_to_itself_is_read(pdf):
    """TCPDF ve tFPDF her belgeye bu tabloyu yazar."""
    result = read(pdf, b"1 beginbfrange <0000> <FFFF> <0000> endbfrange")

    assert texts(result, 0x41, 0x11F, 0x15F, length=2) == ["A", "ğ", "ş"]


def test_code_past_its_last_byte_is_unknown_when_the_text_carries_too(pdf):
    """Böyle bir aralığı görüntüleyiciler farklı okur."""
    result = read(pdf, b"1 beginbfrange <0000> <FFFF> <4E00> endbfrange")

    assert texts(result, 0xFF, 0x100, 0x101, length=2) == ["\u4eff", None, None]


def test_code_past_its_last_byte_may_have_a_long_text(pdf):
    """Metni kod sayılamayacak kadar uzun olan aralık da okunur."""
    result = read(
        pdf, b"1 beginbfrange <0000> <01FF> <006600660069> endbfrange"
    )

    assert texts(result, 0x00, 0x01, 0x100, length=2) == ["ffi", "ffj", None]


def test_code_may_pass_its_last_byte_while_the_text_does_not_carry(pdf):
    result = read(pdf, b"1 beginbfrange <00FE> <0101> <0061> endbfrange")

    assert texts(result, 0xFE, 0x100, 0x101, length=2) == ["a", "c", "d"]


def test_length_of_the_code_is_part_of_its_identity(pdf):
    result = read(pdf, b"2 beginbfchar <41> <0061> <000042> <0062> endbfchar")

    assert texts(result, 0x41) == ["a"]
    assert texts(result, 0x41, 0x42, length=2) == [None, None]
    assert texts(result, 0x42) == [None]


def test_simple_font_code_may_be_written_with_a_leading_zero(pdf):
    result = read(
        pdf,
        b"1 begincodespacerange <0000> <FFFF> endcodespacerange "
        b"3 beginbfchar <41> <0061> <0042> <0062> <0143> <0063> endbfchar",
    )

    assert texts(result, 0x41, 0x42, 0x43) == ["a", "b", None]


@pytest.mark.parametrize(
    "data",
    [
        b"2 beginbfchar <41> <0061> <0041> <0062> endbfchar",
        (
            b"1 beginbfchar <41> <0061> endbfchar\n"
            b"1 beginbfrange <0040> <0042> <0061> endbfrange"
        ),
    ],
    ids=["characters", "character and range"],
)
def test_leading_zero_that_changes_the_text_is_a_contradiction(pdf, data):
    assert read(pdf, data) is Unresolved.UNKNOWN


def test_code_outside_the_code_space_is_read(pdf):
    """Kodun sınırını fontun kodlaması çizer. Gerçek belgelerde bu aralığı
    eksik bildiren tablolar vardır."""
    result = read(
        pdf,
        b"1 begincodespacerange <10> <20> endcodespacerange " + GOOD_BLOCK,
    )

    assert texts(result, 1) == ["A"]


@pytest.mark.parametrize(
    "target",
    [b"<0000>", b"<E000>", b"<FFFD>", b"<0041000A>"],
    ids=["control", "private use", "replacement", "partly control"],
)
def test_target_that_is_not_text_is_unknown(pdf, target):
    result = read(pdf, b"1 beginbfchar <01> " + target + b" endbfchar")

    assert texts(result, 1) == [None]


@pytest.mark.parametrize(
    "first",
    [b"<D7FF>", b"<DBFFDFFF>"],
    ids=["into the surrogates", "past the last code point"],
)
def test_range_that_leaves_the_text_characters_is_unknown(pdf, first):
    result = read(pdf, b"1 beginbfrange <00> <01> " + first + b" endbfrange")

    assert texts(result, 1) == [None]


def test_surrogate_range_spoils_only_its_own_codes(pdf):
    result = read(
        pdf,
        b"2 beginbfrange <0000> <00FF> <0000> <D800> <D8FF> <D800> endbfrange",
    )

    assert texts(result, 0x41, 0xD800, 0xD8FF, length=2) == [
        "A",
        None,
        None,
    ]


def test_block_may_hold_the_hundred_entries_that_cmaps_allow(pdf):
    result = read(pdf, pairs(100))

    assert texts(result, *range(101)) == ["A"] * 100 + [None]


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
        b"3 beginbfchar <02> <0042> <03> <0043> endbfchar",
        b"1 beginbfchar <02> <0042> <03> <0043> endbfchar",
        b"2 beginbfrange <02> <03> <0042> endbfrange",
        b"-1 beginbfchar endbfchar",
        b"1.5 beginbfchar <02> <0042> endbfchar",
        b"/N beginbfchar <02> <0042> endbfchar",
        b"beginbfchar <02> <0042> endbfchar",
        b"1 1 beginbfchar <02> <0042> endbfchar",
        b"<02> <0042> endbfchar",
        b"1 beginbfrange <02> <0042> endbfchar",
        b"1 beginbfchar 1 beginbfchar <02> <0042> endbfchar",
        b"2 beginbfchar <02> <0042> other <03> <0043> endbfchar",
        b"1 beginbfchar",
        b"1 beginbfrange <02> <04> [<0042>] endbfrange",
        b"1 beginbfrange <02> <02> [<0042> <0043>] endbfrange",
        b"1 beginbfrange <02> <02> [] endbfrange",
        b"1 beginbfrange <05> <02> <0042> endbfrange",
        b"1 beginbfrange <05> <04> [] endbfrange",
        b"1 beginbfrange <02> <0003> <0042> endbfrange",
        b"1 beginbfrange <0102> <000103> <0042> endbfrange",
        b"1 beginbfrange <02> <03> <42> endbfrange",
        b"1 beginbfchar <0000000002> <0042> endbfchar",
        b"1 beginbfchar <02> <" + b"0042" * 257 + b"> endbfchar",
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
        "fewer entries than declared",
        "more entries than declared",
        "fewer ranges than declared",
        "negative count",
        "fractional count",
        "name count",
        "no count",
        "two counts",
        "no begin",
        "begin of the other kind",
        "begin in a block",
        "other command in a block",
        "begin without its end",
        "array shorter than the range",
        "array longer than the range",
        "empty array",
        "reversed range",
        "reversed range with an array",
        "range ends of different lengths",
        "short start of a range",
        "one byte range target",
        "too long code",
        "too long text",
    ],
)
def test_partly_unreadable_map_is_not_used_at_all(pdf, block):
    assert read(pdf, GOOD_BLOCK + block) is Unresolved.UNKNOWN


def test_empty_block_and_empty_map_are_valid(pdf):
    assert texts(read(pdf, b"0 beginbfchar endbfchar " + GOOD_BLOCK), 1) == ["A"]
    assert texts(read(pdf, b""), 1) == [None]


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"% yorum",
        b"<html> merhaba </html>",
        GOOD_BLOCK,
        CODE_SPACE + GOOD_BLOCK + b"endcma",
    ],
    ids=["empty", "comment", "something else", "cut after a block", "cut end"],
)
def test_map_without_its_end_is_not_used(pdf, data):
    """Kaç kodun eksik kaldığı bilinemez."""
    assert read(pdf, data, end=b"") is Unresolved.UNKNOWN


def test_block_left_open_after_the_end_is_not_ignored(pdf):
    result = read(pdf, GOOD_BLOCK + END + b" 1 beginbfchar", end=b"")

    assert result is Unresolved.UNKNOWN


@pytest.mark.parametrize(
    "block",
    [
        b"/Other usecmap ",
        b"1 begincidrange <00> <FF> 0 endcidrange ",
        b"1 begincidchar <02> 7 endcidchar ",
    ],
    ids=["inherited map", "range of glyphs", "single glyph"],
)
@pytest.mark.parametrize("header", [b"", CODE_SPACE])
def test_map_that_needs_an_unsupported_part_is_reported(pdf, header, block):
    result = read(pdf, header + block + GOOD_BLOCK)

    assert result is Unresolved.UNSUPPORTED


def test_map_based_on_another_stream_is_unsupported(pdf):
    stream = pdf.make_stream(GOOD_BLOCK + END, UseCMap=Name("/Other"))

    assert read_unicode_map(stream, budget()) is Unresolved.UNSUPPORTED


def test_named_map_is_unsupported():
    assert (
        read_unicode_map(Name("/Identity-H"), budget())
        is Unresolved.UNSUPPORTED
    )


@pytest.mark.parametrize("missing", [20, 4], ids=["data", "checksum"])
def test_stream_cut_short_is_not_used(pdf, missing):
    stream = pdf.make_stream(b"")
    data = zlib.compress(pairs(100) + END)[:-missing]
    stream.write(data, filter=Name.FlateDecode)

    assert read_unicode_map(stream, budget()) is Unresolved.UNKNOWN


def test_compressed_map_is_read(pdf):
    stream = pdf.make_stream(b"")
    stream.write(zlib.compress(GOOD_BLOCK + END), filter=Name.FlateDecode)

    assert texts(read_unicode_map(stream, budget()), 1) == ["A"]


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


@pytest.mark.parametrize(
    ("limit", "amount"), [("content_bytes", 500), ("instructions", 250)]
)
def test_maps_share_the_limits_of_the_page(pdf, limit, amount):
    """Aynı akışı kullanan çok sayıda font, onu her kez yeniden okutur."""
    stream = pdf.make_stream(b"q " * 100)
    shared = budget(**{limit: amount})

    for _ in range(2):
        read_unicode_map(stream, shared)

    with pytest.raises(ContentLimitError):
        read_unicode_map(stream, shared)


EMPTY_FLATE = zlib.compress(b"")


@pytest.mark.parametrize(
    ("data", "filter_name"),
    [
        (b"\xff" * 2000, "/FlateDecode"),
        (
            EMPTY_FLATE[:2] + b"\0\0\0\xff\xff" * 400 + EMPTY_FLATE[2:],
            "/FlateDecode",
        ),
        (b"\xff" * 2000, "/LZWDecode"),
    ],
    ids=["damaged", "empty blocks", "unmeasured"],
)
def test_stream_that_opens_to_nothing_is_not_free(pdf, data, filter_name):
    """Açılması zaman alır ama veri vermez."""
    checks = []
    stream = pdf.make_stream(b"")
    stream.write(data, filter=Name(filter_name))
    shared = budget(lambda: checks.append(None), content_bytes=5000)

    for _ in range(2):
        assert read_unicode_map(stream, shared) is Unresolved.UNKNOWN

    assert len(checks) == 2

    with pytest.raises(ContentLimitError):
        read_unicode_map(stream, shared)


def test_layers_of_a_doubly_compressed_map_are_counted(pdf):
    """Dış katman küçük, ara katman büyük, sonuç yine küçüktür."""
    inner = EMPTY_FLATE[:2] + b"\0\0\0\xff\xff" * 20_000 + EMPTY_FLATE[2:]
    stream = pdf.make_stream(b"")
    stream.write(
        zlib.compress(inner),
        filter=Array([Name.FlateDecode, Name.FlateDecode]),
    )

    with pytest.raises(ContentLimitError):
        read_unicode_map(stream, budget(content_bytes=len(inner) // 2))


def test_cancellation_is_not_swallowed(pdf):
    def cancel():
        raise Cancelled

    with pytest.raises(Cancelled):
        read_unicode_map(pdf.make_stream(GOOD_BLOCK), budget(cancel))
