"""İçerik akışındaki renklerin çevrilmesi: yalnızca renk işleçleri değişir."""

import pytest
from pikepdf import Array, Name

from pdf_reme.application.color_mode import ColorMode
from pdf_reme.infrastructure.pdf.color.color_spaces import UnsafeColorError
from pdf_reme.infrastructure.pdf.color.content_colors import (
    GRAY_PATTERN_NAME,
    InlineImageError,
    recolor_content,
)
from pdf_reme.infrastructure.pdf.color.path_shape import is_line_or_symbol

SPACES = {
    "Cs1": Name.DeviceRGB,
    "Pat": Name.Pattern,
    "Tint": Array([Name.Pattern, Name.DeviceRGB]),
}


def mean_grays(space, colors):
    return {color: round(sum(color) / len(color), 3) for color in colors}


def convert(content, mode=ColorMode.GRAYSCALE, inherits_color=False):
    return recolor_content(
        content, SPACES.__getitem__, mean_grays, mode, inherits_color
    )


def gray(content, **options):
    return convert(content, **options).data


def ink(content, **options):
    return convert(content, ColorMode.BLACK_WHITE, **options).data


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"1 0 0.5 rg", b" 0.5 g"),
        (b"0 0 1 RG 1 w", b" 0.333 G 1 w"),
        (b"0 0 0 1 k", b" 0.25 g"),
        (b"/Cs1 cs .9 .6 .3 sc", b" 0 g 0.6 g"),
        (b"/Cs1 CS .9 .6 .3 SCN", b" 0 G 0.6 G"),
        (b"q\n1 1 0 rg\r\n0 0 9 9 re f Q", b"q 0.667 g\r\n0 0 9 9 re f Q"),
    ],
)
def test_color_operators_become_gray(content, expected):
    result = convert(content)

    assert result.data == expected
    assert result.is_changed


@pytest.mark.parametrize(
    "content",
    [
        b"BT /F1 12 Tf (1 0 0 rg) Tj ET",
        rb"(kapal\) 1 0 0 rg (ic ice)) Tj",
        b"<31203020302072672072> Tj",
        b"% 1 0 0 rg\n0 0 9 9 re f",
        b"/rg gs /k Do",
        b"/Span <</Lang (tr) /Color [1 0 0]>> BDC EMC",
        b"1 0 0 krg",
        b"BI /W 2 /H 2 /BPC 1 /IM true ID \x81 rg \x00 EI Q",
    ],
)
def test_everything_else_stays_byte_for_byte(content):
    result = convert(content)

    assert result.data == content
    assert not result.is_changed


def test_gray_content_is_not_a_change():
    assert not convert(b"0.4 g 0 0 9 9 re f").is_changed
    assert convert(b"0.4 g 0 0 9 9 re f", ColorMode.BLACK_WHITE).is_changed


def test_color_space_follows_the_graphics_state():
    content = b"/Cs1 cs q 0 g .5 sc Q 0 .3 .6 sc"

    assert gray(content) == b" 0 g q 0 g 0.5 g Q 0.3 g"


def test_patterns_keep_their_name():
    assert gray(b"/Pat cs /P0 scn") == b"/Pat cs /P0 scn"

    tinted = convert(b"/Tint cs 1 0 .5 /P0 scn")

    assert tinted.uses_gray_pattern
    assert tinted.data == b"/%s cs 0.5 /P0 scn" % GRAY_PATTERN_NAME.encode()


@pytest.mark.parametrize(
    "content",
    [
        b"1 0 rg",
        b"x 0 0 rg",
        b"cs",
        b"(kapanmayan 1 0 0 rg",
        b"BI /W 1 /H 1 /IM true",
    ],
)
def test_unreadable_colors_are_not_guessed(content):
    with pytest.raises(UnsafeColorError):
        convert(content)


def test_form_does_not_guess_the_color_space_of_its_caller():
    with pytest.raises(UnsafeColorError):
        convert(b"1 0 0 sc", inherits_color=True)


@pytest.mark.parametrize(
    ("settings", "mode"),
    [
        (b"/W 1 /H 1 /BPC 8 /CS /RGB", ColorMode.GRAYSCALE),
        (b"/W 1 /H 1 /BPC 8 /CS /G", ColorMode.BLACK_WHITE),
    ],
)
def test_colored_inline_image_is_reported(settings, mode):
    with pytest.raises(InlineImageError):
        convert(b"BI " + settings + b" ID abc EI", mode)


# ----------------------------------------------------------------------
# Siyah-beyaz
# ----------------------------------------------------------------------

AREA = b"0 0 200 80 re f"
LINE = b"0 0 200 1 re f"
TRIANGLE = b"0 0 m 20 0 l 10 20 l h f"


@pytest.mark.parametrize(
    ("tone", "drawing", "value"),
    [
        # Soluk yazı ve çizgi siyah, aynı tondaki zemin beyaz olur.
        (b".75", b"BT (a) Tj ET", b"0"),
        (b".75", LINE, b"0"),
        (b".75", TRIANGLE, b"0"),
        (b".75", AREA, b"1"),
        (b".75", b"0 0 300 300 re 10 0 0 10 5 5 re f", b"1"),
        (b".95", b"BT (a) Tj ET", b"1"),
        (b".5", AREA, b"0"),
        (b".75", b"/Mask Do", b"0"),
    ],
)
def test_ink_and_area_have_their_own_threshold(tone, drawing, value):
    changed = ink(tone + b" g " + drawing)
    states = [part for part in changed.split(b" g") if part.strip()]

    assert changed.endswith(drawing)
    assert states[-2].split()[-1] == value


def test_text_after_an_area_gets_its_own_color_back():
    changed = ink(b".75 g " + AREA + b" BT (a) Tj ET")

    assert changed.split() == (b"0 g 1 g " + AREA + b" 0 g BT (a) Tj ET").split()


def test_restored_state_forgets_the_inner_color():
    changed = ink(b"q .75 g " + AREA + b" Q BT (a) Tj ET")

    assert changed.endswith(b" Q BT (a) Tj ET")


def test_scaling_decides_what_is_a_symbol():
    small = b"0 0 m 400 0 l 200 400 l h f"

    assert ink(b".75 g .05 0 0 .05 0 0 cm " + small).count(b" g") == 1
    assert ink(b".75 g " + small).count(b" g") == 2


# ----------------------------------------------------------------------
# Yolun biçimi
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (b"0 0 300 1 re", True),
        (b"0 0 300 1 re 0 50 300 1 re", True),
        (b"0 0 300 10 re", True),
        (b"0 0 300 1 re 0 50 300 90 re", False),
        (b"0 0 30 30 re", False),
        (b"0 0 m 30 0 l 15 30 l h", True),
        (b"0 0 m 300 0 l 150 300 l h", False),
        (b"0 0 m 5 5 5 10 0 15 c 9 9 20 20 v 1 1 0 0 y h", True),
        (b"0 0 m", False),
        (b"", False),
        (b"0 re", False),
        (b"a b m", False),
    ],
)
def test_lines_and_symbols_are_told_from_areas(path, expected):
    assert is_line_or_symbol(path, 1.0) is expected
