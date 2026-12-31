"""Gömülü font programlarının (CFF, Type 1, TrueType) okunması."""

import random

import pytest
from font_programs import cff, type1

from pdf_reme.infrastructure.pdf.fonts.cff import CffProgram
from pdf_reme.infrastructure.pdf.fonts.embedded_glyphs import (
    EmbeddedGlyphs,
    composite_glyphs,
    simple_glyphs,
)
from pdf_reme.infrastructure.pdf.fonts.embedding import (
    FONT_DIRECTORY,
    LIBERATION_SANS,
    FontStack,
)
from pdf_reme.infrastructure.pdf.fonts.encodings import FontEncoding
from pdf_reme.infrastructure.pdf.fonts.font_program import _parsed
from pdf_reme.infrastructure.pdf.fonts.font_stream import PROGRAM_ERRORS
from pdf_reme.infrastructure.pdf.fonts.sfnt import SfntProgram
from pdf_reme.infrastructure.pdf.fonts.type1 import Type1Program

GLYPHS = {"A": (600, True), "space": (250, False), "gbreve": (550, True)}
BUILT_IN = FontEncoding({}, is_built_in=True)


@pytest.fixture(scope="module")
def liberation():
    (font, *_) = FontStack(LIBERATION_SANS, False).fonts()

    return (FONT_DIRECTORY / f"{font.name}.ttf").read_bytes()


def glyphs_of(data, finder):
    return EmbeddedGlyphs(lambda: _parsed(data), finder)


@pytest.mark.parametrize(
    "data",
    [cff(GLYPHS), type1(GLYPHS), type1(GLYPHS, is_hex=True)],
    ids=["cff", "type1", "type1-hex"],
)
def test_names_widths_and_ink(data):
    program = _parsed(data)

    for name, (width, draws) in GLYPHS.items():
        glyph = program.glyph_by_name(name)
        assert program.glyph_name(glyph) == name
        assert program.advance(glyph) == pytest.approx(width / 1000)
        assert program.is_blank(glyph) is not draws

    assert program.glyph_by_name("B") is None
    assert program.advance(99) is None
    assert program.is_blank(99)


def test_pfb_segments_are_joined():
    data = type1(GLYPHS)
    split = data.index(b"eexec\n") + len(b"eexec\n")
    parts = [
        bytes([0x80, kind]) + len(part).to_bytes(4, "little") + part
        for kind, part in ((1, data[:split]), (2, data[split:]))
    ]

    program = _parsed(b"".join(parts) + b"\x80\x03")

    assert program.advance(program.glyph_by_name("A")) == pytest.approx(0.6)


def test_built_in_encodings():
    assert CffProgram(cff(GLYPHS, encoding=(65, 32, 200))).encoding == {
        65: "A",
        32: "space",
        200: "gbreve",
    }
    own = "256 array\ndup 200 /gbreve put\ndup 7 /.notdef put\nreadonly def"
    assert Type1Program(type1(GLYPHS, encoding=own)).encoding == {200: "gbreve"}
    assert Type1Program(type1(GLYPHS)).encoding[65] == "A"


def test_cid_is_not_the_glyph_order():
    program = CffProgram(cff(GLYPHS, cids=(40, 7, 300)))

    assert program.is_cid
    assert [program.glyph_of_cid(cid) for cid in (40, 7, 300, 1)] == [1, 2, 3, None]
    assert program.advance(program.glyph_of_cid(300)) == pytest.approx(0.55)
    # CID fontunun harf adı yoktur; metni belgeden gelmelidir.
    assert program.glyph_name(1) is None


def test_symbolic_truetype_code_goes_through_the_font_table(liberation):
    program = SfntProgram(liberation)
    glyph = program.unicode_cmap[ord("ğ")]
    cid_map = bytes(2 * 5) + glyph.to_bytes(2)

    assert program.unicode_of_glyph[glyph] == ["ğ"]
    glyphs = glyphs_of(liberation, composite_glyphs(cid_map))
    width = program.advance(glyph)
    assert glyphs.text(5) == "ğ"
    assert glyphs.shows(5, "ğ", width)
    # Harf doğru ama belgenin yazdığı genişlik başka.
    assert not glyphs.shows(5, "ğ", width + 0.05)
    assert not glyphs.shows(5, "g", width)
    # Eşlemede 0 olan ve eşlemenin dışında kalan kodlar.
    assert glyphs.text(4) is None
    assert glyphs.text(500) is None


def test_encoding_name_selects_the_glyph():
    encoding = FontEncoding({200: "ğ", 66: "B"}, {200: "gbreve", 66: "B"})
    glyphs = glyphs_of(cff(GLYPHS), simple_glyphs(encoding, is_symbolic=False))

    assert glyphs.shows(200, "ğ", 0.55)
    # Kodlama "B" der ama programda o harf yoktur; "harf yok" kutusu çizilir.
    assert not glyphs.shows(66, "B", 0.6)
    assert glyphs.contradicts(66, "B")
    assert not glyphs.contradicts(200, "ğ")


@pytest.mark.parametrize("cid", [0, 9], ids=["notdef", "past the end"])
@pytest.mark.parametrize("cids", [None, (1, 2, 3)], ids=["order", "cid"])
def test_code_without_a_glyph_does_not_draw_its_letter(cid, cids):
    glyphs = glyphs_of(cff(GLYPHS, cids=cids), composite_glyphs(None))

    assert glyphs.contradicts(cid, "B")
    # 1 numaralı harf vardır; CID fontunda adı bilinmese de çelişmez.
    assert not glyphs.contradicts(1, "A")


def test_cid_map_decides_whether_the_glyph_exists(liberation):
    glyph = SfntProgram(liberation).unicode_cmap[ord("B")]
    cid_map = b"".join(
        gid.to_bytes(2) for gid in (0, glyph, 0, 0xFFFF)
    )
    glyphs = glyphs_of(liberation, composite_glyphs(cid_map))

    assert not glyphs.contradicts(1, "B")
    assert all(glyphs.contradicts(cid, "B") for cid in (0, 2, 3, 4))


def test_missing_glyph_may_stand_for_a_space_unless_it_draws(liberation):
    drawn = glyphs_of(cff(GLYPHS), composite_glyphs(None))
    blank = glyphs_of(
        cff({".notdef": (500, False), "A": (600, True)}), composite_glyphs(None)
    )

    assert drawn.contradicts(9, " ")
    assert not blank.contradicts(9, " ")
    assert blank.contradicts(9, "B")


def test_unknown_way_to_the_glyph_is_not_a_missing_glyph():
    encoding = FontEncoding({65: "A"})
    unnamed = glyphs_of(
        cff(GLYPHS, cids=(1, 2, 3)), simple_glyphs(encoding, is_symbolic=False)
    )
    unreadable = EmbeddedGlyphs(
        lambda: None, simple_glyphs(encoding, is_symbolic=False)
    )

    for glyphs in (unnamed, unreadable):
        assert not glyphs.contradicts(65, "A")
        assert not glyphs.shows(65, "A", 0.6)


def test_first_glyph_of_a_type1_program_is_a_letter():
    glyphs = glyphs_of(type1(GLYPHS), simple_glyphs(BUILT_IN, is_symbolic=False))

    assert Type1Program(type1(GLYPHS)).glyph_by_name("A") == 0
    assert glyphs.text(65) == "A"
    assert glyphs.shows(65, "A", 0.6)


@pytest.mark.parametrize(
    ("name", "text"),
    [("a.sc", "a"), ("one.oldstyle", "1"), ("twosuperior", "2")],
)
def test_another_form_of_a_letter_is_not_the_plain_letter(name, text):
    encoding = FontEncoding({1: text}, {1: name})
    data = cff({name: (500, True)})
    glyphs = glyphs_of(data, simple_glyphs(encoding, is_symbolic=False))

    assert not glyphs.shows(1, text, 0.5)
    assert glyphs.contradicts(1, text)


def test_raised_digit_that_is_read_as_raised_is_accepted():
    encoding = FontEncoding({1: "²"}, {1: "twosuperior"})
    data = cff({"twosuperior": (300, True)})
    glyphs = glyphs_of(data, simple_glyphs(encoding, is_symbolic=False))

    assert glyphs.shows(1, "²", 0.3)


def test_old_dot_section_operator_does_not_hide_the_letter():
    data = cff({"i": (600, True)}, before_drawing=b"\x0c\x00")
    program = CffProgram(data)
    glyph = program.glyph_by_name("i")

    assert program.advance(glyph) == pytest.approx(0.6)
    assert not program.is_blank(glyph)


def test_blank_glyph_does_not_prove_a_letter():
    empty = cff({"A": (600, False)}, encoding=(65,))
    glyphs = glyphs_of(empty, simple_glyphs(BUILT_IN, is_symbolic=False))

    assert glyphs.text(65) == "A"
    assert not glyphs.shows(65, "A", 0.6)


def test_unencrypted_noise_and_unknown_formats_are_refused():
    for data in (b"", b"OTTO", b"%!PS", b"\x01\x00\x04\x04", b"wOFF" * 9):
        try:
            program = _parsed(data)
        except PROGRAM_ERRORS:
            continue

        assert program.glyph_count == 0


@pytest.mark.parametrize("kind", ["cff", "cid", "type1", "truetype"])
def test_damaged_programs_never_crash(kind, liberation):
    data = {
        "cff": cff(GLYPHS, encoding=(65, 32, 200)),
        "cid": cff(GLYPHS, cids=(40, 7, 300)),
        "type1": type1(GLYPHS),
        "truetype": liberation,
    }[kind]
    choice = random.Random(kind)
    # Büyük TrueType dosyasında yalnızca başlık ve tablo dizini bozulur.
    reach = min(len(data), 600)
    finders = [
        simple_glyphs(BUILT_IN, is_symbolic=True),
        simple_glyphs(BUILT_IN, is_symbolic=False),
        composite_glyphs(None),
    ]

    for _ in range(60 if kind == "truetype" else 600):
        damaged = bytearray(data)

        for _ in range(choice.randint(1, 4)):
            damaged[choice.randrange(reach)] = choice.randrange(256)

        damaged = bytes(damaged[: choice.choice((len(data), reach // 2))])

        try:
            program = _parsed(damaged)
        except PROGRAM_ERRORS:
            continue

        for finder in finders:
            glyphs = EmbeddedGlyphs(lambda program=program: program, finder)

            for code in (0, 32, 40, 65, 200, 300):
                glyphs.text(code)
                glyphs.shows(code, "A", 0.6)
