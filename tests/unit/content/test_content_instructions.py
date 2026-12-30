"""Komutların sınırları, işlenenleri ve özgün baytları."""

import pytest

from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.instructions import (
    MAX_OPERANDS,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams


def budget(check=lambda: None):
    return ContentBudget(ContentLimits(), check)


def read(*streams):
    """Komutların kısa hali: (işleç, işlenenler, özgün baytlar)."""
    content = ContentStreams(streams)
    found = []
    is_complete = read_instructions(content, found.append, budget())

    assert [item.index for item in found] == list(range(len(found)))

    return is_complete, [
        (
            item.operator,
            item.operands,
            b"|".join(content.pieces(content.span(item.start, item.end))),
        )
        for item in found
    ]


@pytest.mark.parametrize(
    ("content", "operator", "operands"),
    [
        (b"(AB) Tj", "Tj", (b"AB",)),
        (b"(AB)Tj", "Tj", (b"AB",)),
        (b"(a\\)b) Tj", "Tj", (b"a)b",)),
        (b"(a(b(c))d) Tj", "Tj", (b"a(b(c))d",)),
        (b"(\\101\\60\\0) Tj", "Tj", (b"A0\0",)),
        (b"(a\\\nb\\n) Tj", "Tj", (b"ab\n",)),
        (b"(a % b) Tj", "Tj", (b"a % b",)),
        (b"(Tj ET) Tj", "Tj", (b"Tj ET",)),
        (b"<41 4 2 5> Tj", "Tj", (b"ABP",)),
        (b"<00200041> Tj", "Tj", (b"\0 \0A",)),
        (b"() Tj", "Tj", (b"",)),
        (
            b"[(A)-120.5(B)] TJ",
            "TJ",
            ((b"A", -120.5, b"B"),),
        ),
        (b"[] TJ", "TJ", ((),)),
        (b"-.5 +2 4. Td", "Td", (-0.5, 2.0, 4.0)),
        (b"/F#31 12 Tf", "Tf", ("/F1", 12.0)),
        (b"1 % (x) Tj\n0 0 rg", "rg", (1.0, 0.0, 0.0)),
        (b"T*", "T*", ()),
        (b"2 1 (a) \"", '"', (2.0, 1.0, b"a")),
        (b"/P <</MCID 0>> BDC", "BDC", ("/P", None)),
        (b"[[(a)]] TJ", "TJ", ((None,),)),
        (b"true null XX", "XX", (None, None)),
    ],
)
def test_instruction_and_its_bytes_are_exact(content, operator, operands):
    padded = b"q \t\n  " + content + b"\r\nQ"

    assert read(padded) == (
        True,
        [("q", (), b"q"), (operator, operands, content), ("Q", (), b"Q")],
    )


def test_adjacent_commands_are_separated():
    assert read(b"BT(a)Tj[(b)]TJ<63>Tj/F1 9 Tf") == (
        True,
        [
            ("BT", (), b"BT"),
            ("Tj", (b"a",), b"(a)Tj"),
            ("TJ", ((b"b",),), b"[(b)]TJ"),
            ("Tj", (b"c",), b"<63>Tj"),
            ("Tf", ("/F1", 9.0), b"/F1 9 Tf"),
        ],
    )


def test_comment_before_a_command_is_not_part_of_it():
    assert read(b"% (gizli) Tj\n(a) Tj") == (
        True,
        [("Tj", (b"a",), b"(a) Tj")],
    )


def test_command_split_between_streams_is_one_command():
    assert read(b"BT /F1", b"12 Tf (a)", b"", b"Tj ET") == (
        True,
        [
            ("BT", (), b"BT"),
            ("Tf", ("/F1", 12.0), b"/F1|12 Tf"),
            ("Tj", (b"a",), b"(a)||Tj"),
            ("ET", (), b"ET"),
        ],
    )


def test_streams_do_not_join_words():
    """"1" ile "2" yan yana gelince 12 olmamalıdır."""
    assert read(b"1", b"2 Td")[1] == [("Td", (1.0, 2.0), b"1|2 Td")]


@pytest.mark.parametrize(
    ("streams", "operands"),
    [
        ((b"[(ab", b"cd)] TJ"), None),
        ((b"(ab", b"cd) Tj"), None),
        # Onaltılık metinde boşluk anlam taşımaz; değer kesindir.
        ((b"<4", b"1> Tj"), (b"A",)),
    ],
    ids=["array", "literal", "hexadecimal"],
)
def test_string_split_between_streams_is_not_guessed(streams, operands):
    assert read(*streams)[1] == [
        (streams[1][-2:].decode(), operands, b"|".join(streams))
    ]


def test_inline_image_is_a_single_command():
    image = b"BI /W 5 /H 1 /BPC 8 /CS /G ID \x00(Tj\xff EI"

    assert read(b"q ", image + b" Q") == (
        True,
        [("q", (), b"q"), ("BI", (), image), ("Q", (), b"Q")],
    )


def test_image_data_is_not_read_as_commands():
    image = b"BI /W 14 /H 1 /BPC 8 /CS /G ID (x) Tj EIx Q q EI"

    assert [item[0] for item in read(b"q " + image + b" Q")[1]] == [
        "q",
        "BI",
        "Q",
    ]


@pytest.mark.parametrize(
    "content",
    [b"q 1 0 0", b"q (a", b"q [1 2", b"q BI /W 1 ID x", b"q ) Q", b"q >> Q"],
)
def test_unfinished_or_unreadable_content_is_reported(content):
    is_complete, found = read(content)

    assert not is_complete
    assert found[0] == ("q", (), b"q")


def test_excess_operands_are_not_collected():
    limit = b"0 " * MAX_OPERANDS
    _, found = read(limit + b"scn " + limit + b"0 scn")

    assert [item[1] for item in found] == [(0.0,) * MAX_OPERANDS, None]


def test_huge_number_is_unknown_rather_than_infinite():
    assert read(b"1" + b"0" * 400 + b" Tc")[1][0][:2] == ("Tc", (None,))


def test_error_of_the_receiver_is_not_swallowed():
    class Stop(Exception):
        pass

    def stop(_):
        raise Stop

    with pytest.raises(Stop):
        read_instructions(ContentStreams([b"q Q"]), stop, budget())


@pytest.mark.parametrize(
    "content",
    [b"0 " * 5000, b"[" + b"0 " * 5000 + b"] TJ"],
    ids=["operands without a command", "one long array"],
)
def test_cancellation_does_not_wait_for_a_command(content):
    checks = []
    read_instructions(
        ContentStreams([content]),
        lambda _: None,
        budget(lambda: checks.append(None)),
    )

    assert len(checks) >= 5
