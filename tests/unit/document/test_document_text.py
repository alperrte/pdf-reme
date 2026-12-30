"""Karakter kodu, Unicode metin ve görüntü birbirinin yerine geçmez."""

from uuid import uuid4

import pytest

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Box, Matrix, Point
from pdf_reme.domain.document.source import (
    ContentSpan,
    ObjectId,
    PageReference,
    ResourceCategory,
    ResourceReference,
    SourceReference,
    StreamPosition,
)
from pdf_reme.domain.document.text import (
    Color,
    ColorSpace,
    Glyph,
    TextStyle,
    Unresolved,
)
from pdf_reme.domain.document.values import DocumentValueError

PAGE = PageReference(uuid4(), 0)
SOURCE = SourceReference(
    PAGE, (), 4, ContentSpan(StreamPosition(0, 10), StreamPosition(0, 40))
)
FONT = ResourceReference(
    PAGE, (), ResourceCategory.FONT, "/F1", ObjectId(12)
)
BLACK = Color(ColorSpace.GRAY, (0,))
CLEAN = frozenset()


def style(font=FONT, color=BLACK, size=12):
    return TextStyle(font, size, color)


def glyph(code=b"A", text="A", *, offset=0, element=0, **changes):
    values = {
        "source": SOURCE,
        "style": style(),
        "origin": Point(0, 3),
        "advance": Point(6, 0),
        "quad": Box(0, 0, 6, 12).transformed(Matrix.identity()),
        "reasons": CLEAN,
        **changes,
    }

    return Glyph(
        element=element, offset=offset, code=code, text=text, **values
    )


@pytest.mark.parametrize(
    ("code", "text"),
    [
        (b"\x01", "ﬁ"),
        (b"\x02", "fi"),
        (b"\x00\x41", "İ"),
        (b"\x03", "ğ"),
        (b"\x04", "g\u0306"),
        (b"\x8f\xa1\xa1", "丂"),
    ],
    ids=[
        "ligature character",
        "ligature as two letters",
        "two byte code",
        "Turkish",
        "combining mark",
        "three byte code",
    ],
)
def test_code_and_text_are_kept_exactly(code, text):
    result = glyph(code, text)

    assert (result.code, result.text) == (code, text)


def test_code_length_is_part_of_the_code():
    assert glyph(b"\x00A") != glyph(b"A")


def test_repeated_text_is_distinguished_by_its_position():
    letters = {
        glyph(offset=0),
        glyph(offset=1),
        glyph(offset=0, element=2),
    }

    assert len(letters) == 3


@pytest.mark.parametrize("state", list(Unresolved))
def test_unknown_text_is_stated_with_its_reason(state):
    reasons = frozenset({EditabilityReason.UNKNOWN_CHARACTER})

    assert glyph(text=state, reasons=reasons).text is state

    with pytest.raises(DocumentValueError):
        glyph(text=state)


def test_unknown_font_cannot_look_unobstructed():
    unknown = style(font=Unresolved.UNSUPPORTED)

    with pytest.raises(DocumentValueError):
        glyph(style=unknown)

    glyph(
        style=unknown,
        reasons=frozenset({EditabilityReason.UNSUPPORTED_FONT}),
    )


@pytest.mark.parametrize("text", ["", None])
def test_missing_text_is_not_an_empty_string(text):
    with pytest.raises(DocumentValueError):
        glyph(text=text, reasons=frozenset(EditabilityReason))


@pytest.mark.parametrize("code", [b"", bytearray(b"A"), "A"])
def test_invalid_code_is_refused(code):
    with pytest.raises(DocumentValueError):
        glyph(code)


def test_mutable_reasons_cannot_enter_the_model():
    with pytest.raises(DocumentValueError):
        glyph(reasons={EditabilityReason.DAMAGED_CONTENT})


@pytest.mark.parametrize(
    "change",
    [
        {"source": None},
        {"text": ["A"]},
        # Değeri metin olan enum, metin değildir.
        {"text": EditabilityReason.DAMAGED_CONTENT},
        {"style": None},
        {"origin": (0, 3)},
        {"advance": None},
        {"quad": []},
        {"quad": Box(0, 0, 6, 12)},
        {"reasons": frozenset({"bad"})},
        # Enum'a eşit sayılan düz metin de neden değildir.
        {"reasons": frozenset({"damaged_content"})},
    ],
    ids=lambda change: "-".join(change),
)
def test_glyph_refuses_values_of_another_type(change):
    with pytest.raises(DocumentValueError):
        glyph(**change)


def test_unknown_font_does_not_skip_the_source_check():
    with pytest.raises(DocumentValueError):
        glyph(
            source=None,
            style=style(font=Unresolved.UNKNOWN),
            reasons=frozenset({EditabilityReason.UNSUPPORTED_FONT}),
        )


@pytest.mark.parametrize(
    "create",
    [
        lambda: glyph(text=["gizli"]),
        lambda: glyph(code="gizli"),
        lambda: glyph(element="gizli"),
        lambda: Point("gizli", 0),
        lambda: ResourceReference(
            PAGE, (), ResourceCategory.FONT, "gizli", None
        ),
    ],
)
def test_document_text_does_not_leak_into_the_error(create):
    with pytest.raises(DocumentValueError) as error:
        create()

    assert "gizli" not in str(error.value)


def test_equal_glyphs_have_the_same_hash():
    assert glyph() == glyph()
    assert len({glyph(), glyph(), glyph(text="B")}) == 2


def test_glyph_font_must_be_reachable_from_its_command():
    image = ResourceReference(PAGE, (), ResourceCategory.XOBJECT, "/F1", None)

    with pytest.raises(DocumentValueError):
        glyph(style=style(font=image))


def test_rotated_letter_keeps_its_own_corners():
    quad = Box(0, 0, 6, 12).transformed(Matrix(0, 1, -1, 0, 50, 50))

    assert glyph(quad=quad).quad.bounds == Box(38, 50, 50, 56)


def test_color_keeps_its_space_and_copies_its_components():
    components = [0, 0.5, 1]
    color = Color(ColorSpace.RGB, components)
    components[0] = 1

    assert color.components == (0.0, 0.5, 1.0)
    assert Color(ColorSpace.GRAY, (0,)) != Color(ColorSpace.RGB, (0, 0, 0))


@pytest.mark.parametrize(
    ("space", "components"),
    [
        (ColorSpace.RGB, (0,)),
        (ColorSpace.CMYK, (0, 0, 0)),
        (ColorSpace.GRAY, (1.01,)),
        (ColorSpace.GRAY, (-0.1,)),
        (ColorSpace.GRAY, (float("nan"),)),
        (ColorSpace.GRAY, (True,)),
        (ColorSpace.GRAY, None),
        (ColorSpace.RGB, {0, 0.5, 1}),
        (3, (0, 0, 0)),
    ],
)
def test_invalid_color_is_refused(space, components):
    with pytest.raises(DocumentValueError):
        Color(space, components)


def test_unknown_color_is_not_black():
    assert style(color=Unresolved.UNKNOWN).fill_color is not BLACK
    assert style(color=Unresolved.UNSUPPORTED) != style()


@pytest.mark.parametrize(
    "name",
    [
        "size",
        "character_spacing",
        "word_spacing",
        "horizontal_scale",
        "rise",
    ],
)
def test_infinite_text_state_is_refused(name):
    values = {"font": FONT, "size": 12, "fill_color": BLACK}

    with pytest.raises(DocumentValueError):
        TextStyle(**{**values, name: float("inf")})


@pytest.mark.parametrize(
    "change",
    [
        {"font": None},
        {"fill_color": None},
        {"stroke_color": None},
        {"rendering_mode": 99},
        {"is_clipped": 1},
    ],
)
def test_missing_state_cannot_pass_as_known(change):
    values = {"font": FONT, "size": 12, "fill_color": BLACK}

    with pytest.raises(DocumentValueError):
        TextStyle(**{**values, **change})


@pytest.mark.parametrize("position", [{"element": -1}, {"offset": -1}])
def test_invalid_position_is_refused(position):
    with pytest.raises(DocumentValueError):
        glyph(**position)
