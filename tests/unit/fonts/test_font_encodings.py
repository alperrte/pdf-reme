"""Kodlama tabloları ve harf adları; beklenen değerler ISO 32000-1, Ek D.2."""

import pytest

from pdf_reme.infrastructure.pdf.fonts.encodings import (
    ENCODINGS,
    STANDARD,
    glyph_name_text,
    readable_text,
)

WIN_ANSI = "/WinAnsiEncoding"
MAC_ROMAN = "/MacRomanEncoding"


@pytest.mark.parametrize(
    ("encoding", "code", "text"),
    [
        (WIN_ANSI, 0x20, " "),
        (WIN_ANSI, 0x27, "'"),
        (WIN_ANSI, 0x41, "A"),
        (WIN_ANSI, 0x60, "`"),
        (WIN_ANSI, 0x80, "€"),
        (WIN_ANSI, 0x92, "’"),
        (WIN_ANSI, 0x9E, "ž"),
        (WIN_ANSI, 0xA0, " "),
        (WIN_ANSI, 0xAD, "-"),
        (WIN_ANSI, 0xFD, "ý"),
        (MAC_ROMAN, 0x27, "'"),
        (MAC_ROMAN, 0x60, "`"),
        (MAC_ROMAN, 0x80, "Ä"),
        (MAC_ROMAN, 0xCA, " "),
        (MAC_ROMAN, 0xD5, "’"),
        (MAC_ROMAN, 0xDB, "¤"),
        (MAC_ROMAN, 0xDE, "ﬁ"),
        (MAC_ROMAN, 0xF5, "ı"),
        (STANDARD, 0x20, " "),
        (STANDARD, 0x27, "’"),
        (STANDARD, 0x41, "A"),
        (STANDARD, 0x60, "‘"),
        (STANDARD, 0xA9, "'"),
        (STANDARD, 0xAD, "›"),
        (STANDARD, 0xAE, "ﬁ"),
        (STANDARD, 0xC1, "`"),
        (STANDARD, 0xD0, "—"),
        (STANDARD, 0xF5, "ı"),
        (STANDARD, 0xFB, "ß"),
    ],
)
def test_code_has_the_character_of_the_annex(encoding, code, text):
    assert ENCODINGS[encoding][code] == text


@pytest.mark.parametrize(
    ("encoding", "code"),
    [
        (WIN_ANSI, 0x00),
        (WIN_ANSI, 0x1F),
        (WIN_ANSI, 0x7F),
        (WIN_ANSI, 0x81),
        (WIN_ANSI, 0x9D),
        (MAC_ROMAN, 0x0A),
        (MAC_ROMAN, 0x7F),
        # Mac OS Roman'da olup PDF'in kodlamasında olmayanlar (Tablo 115).
        (MAC_ROMAN, 0xAD),
        (MAC_ROMAN, 0xBD),
        (MAC_ROMAN, 0xF0),
        (STANDARD, 0x1F),
        (STANDARD, 0x7F),
        (STANDARD, 0x80),
        (STANDARD, 0xA0),
        (STANDARD, 0xB0),
        (STANDARD, 0xFF),
    ],
)
def test_undefined_code_has_no_character(encoding, code):
    assert code not in ENCODINGS[encoding]


@pytest.mark.parametrize(
    ("encoding", "count"),
    [(WIN_ANSI, 218), (MAC_ROMAN, 208), (STANDARD, 149)],
)
def test_encoding_has_as_many_codes_as_the_annex(encoding, count):
    assert len(ENCODINGS[encoding]) == count


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("A", "A"),
        ("space", " "),
        ("quotesingle", "'"),
        ("quoteright", "’"),
        ("Euro", "€"),
        ("Gbreve", "Ğ"),
        ("gbreve", "ğ"),
        ("Idotaccent", "İ"),
        ("dotlessi", "ı"),
        ("Scedilla", "Ş"),
        ("scedilla", "ş"),
        ("ff", "ﬀ"),
        ("fi", "ﬁ"),
        ("fl", "ﬂ"),
        ("ffi", "ﬃ"),
        ("ffl", "ﬄ"),
    ],
)
def test_glyph_name_gives_its_character(name, text):
    assert glyph_name_text(name) == text


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("uni0041", "A"),
        ("uni011F", "ğ"),
        ("uni00660069", "fi"),
        ("uni005400680065", "The"),
        ("u0041", "A"),
        ("u1F600", "\U0001f600"),
        ("u02003E", "\U0002003e"),
        ("f_i", "fi"),
        ("f_f_l", "ffl"),
        ("uni0066_i", "fi"),
        ("a.sc", "a"),
        ("uni0041.alt", "A"),
        ("f_i.liga", "fi"),
    ],
)
def test_composed_glyph_name_follows_the_glyph_list_rules(name, text):
    assert glyph_name_text(name) == text


@pytest.mark.parametrize(
    "name",
    [
        "",
        ".notdef",
        "g42",
        "foo",
        "f_foo",
        "f_",
        "_",
        "uni",
        "uni41",
        "uni00410",
        # Onaltılık rakamlar büyük harf olmak zorundadır.
        "uni00e7",
        "uniXYZW",
        "u41",
        "u1234567",
        "u110000",
    ],
)
def test_unknown_or_malformed_glyph_name_is_not_guessed(name):
    assert glyph_name_text(name) is None


@pytest.mark.parametrize(
    "name",
    ["uniD800", "uniD83DDE00", "uDFFF", "uniE000", "u100000", "uni0000"],
    ids=[
        "surrogate",
        "surrogate pair",
        "low surrogate",
        "private use",
        "supplementary private use",
        "control",
    ],
)
def test_glyph_name_of_something_other_than_text_is_unknown(name):
    assert glyph_name_text(name) is None


@pytest.mark.parametrize("text", ["A", "İğ", "fi", "\U0001f600", " "])
def test_real_text_is_readable(text):
    assert readable_text(text) == text


@pytest.mark.parametrize(
    "text",
    ["", "\x00", "A\n", "\ue000", chr(0xD800), "\ufffd", "\uffff"],
    ids=[
        "empty",
        "null",
        "line feed",
        "private use",
        "surrogate",
        "replacement",
        "noncharacter",
    ],
)
def test_value_that_is_not_text_is_unknown(text):
    assert readable_text(text) is None
