"""Görselin yerini hesaplayan geometri."""

import math

import pytest

from pdf_reme.application.editing.image_layout import (
    HANDLES,
    Alignment,
    FitMode,
    Handle,
    aligned,
    center_of,
    centered,
    crop_window,
    dragged,
    first_size,
    flipped,
    frame_of,
    free_shift,
    in_space,
    moved,
    replaced,
    resolution,
    rotated,
    sides,
    snap,
    snap_lines,
    spanned,
    turned,
    upright,
    window_dragged,
    window_moved,
    with_crop_window,
    with_size,
)
from pdf_reme.application.editing.images import ImagePlacement
from pdf_reme.domain.document.geometry import Box, Matrix, Point

PAGE = (600, 800)
# Sayfada 100, 200 noktasında duran 120 x 80 görsel.
PLAIN = ImagePlacement(Matrix(120, 0, 0, 80, 100, 200))
# PDF'lerde görülen yönler: ters, aynalı, çeyrek dönük, eğik ve kırpılmış.
PLACEMENTS = {
    "düz": PLAIN,
    "baş aşağı saklanmış": ImagePlacement(Matrix(120, 0, 0, -80, 100, 280)),
    "aynalı": ImagePlacement(Matrix(-120, 0, 0, 80, 220, 200)),
    "çeyrek dönük": ImagePlacement(Matrix(0, 80, -120, 0, 220, 200)),
    "eğik": rotated(PLAIN, 20),
    "kırpılmış": ImagePlacement(
        Matrix(240, 0, 0, 160, 40, 160), Box(0.25, 0.25, 0.75, 0.75)
    ),
}


def close(box: Box) -> object:
    return pytest.approx(
        (box.left, box.bottom, box.right, box.top), abs=1e-6
    )


def corners(placement: ImagePlacement) -> tuple[float, ...]:
    box = placement.outline.bounds

    return box.left, box.bottom, box.right, box.top


@pytest.fixture(params=PLACEMENTS.values(), ids=PLACEMENTS.keys())
def placement(request: pytest.FixtureRequest) -> ImagePlacement:
    return request.param


def test_every_orientation_has_an_upright_frame(placement) -> None:
    turn, frame = upright(placement.matrix)

    assert turn @ frame == placement.matrix or all(
        math.isclose(a, b, abs_tol=1e-9)
        for a, b in zip(
            _values(turn @ frame), _values(placement.matrix), strict=True
        )
    )
    assert frame.a * frame.d - frame.b * frame.c > 0
    assert frame.a > 0
    assert frame.d > 0


def _values(matrix: Matrix) -> tuple[float, ...]:
    return matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f


def test_all_orientations_show_the_same_size(placement) -> None:
    assert sides(frame_of(placement)) == pytest.approx((120, 80))


@pytest.mark.parametrize("handle", HANDLES, ids=lambda one: f"{one.x},{one.y}")
def test_the_opposite_side_stays_while_resizing(placement, handle) -> None:
    frame = frame_of(placement)
    fixed = frame.apply(handle.opposite)
    target = frame.apply(
        Point(handle.x * 2 - handle.opposite.x, handle.y * 2 - 0.5)
    )

    result = frame_of(
        dragged(placement, handle, target, keeps_ratio=False)
    ).apply(handle.opposite)

    assert (result.x, result.y) == pytest.approx((fixed.x, fixed.y))


def test_an_edge_changes_one_side_only(placement) -> None:
    frame = frame_of(placement)
    result = dragged(
        placement, Handle(1, 0.5), frame.apply(Point(1.5, 9)), keeps_ratio=True
    )

    assert sides(frame_of(result)) == pytest.approx((180, 80))


def test_a_corner_keeps_the_ratio_when_asked(placement) -> None:
    frame = frame_of(placement)
    pointer = frame.apply(Point(2, 1.4))

    locked = sides(
        frame_of(dragged(placement, Handle(1, 1), pointer, keeps_ratio=True))
    )
    free = sides(
        frame_of(dragged(placement, Handle(1, 1), pointer, keeps_ratio=False))
    )

    assert locked[0] / locked[1] == pytest.approx(1.5)
    assert free == pytest.approx((240, 112))


@pytest.mark.parametrize("keeps_ratio", [True, False])
def test_resizing_never_turns_or_collapses_the_image(
    placement, keeps_ratio
) -> None:
    pointer = frame_of(placement).apply(Point(-4, -4))
    result = dragged(
        placement,
        Handle(1, 1),
        pointer,
        keeps_ratio=keeps_ratio,
        min_side=10,
    )
    width, height = sides(frame_of(result))

    assert min(width, height) == pytest.approx(10)
    assert max(width, height) == pytest.approx(15 if keeps_ratio else 10)


def test_an_image_below_the_limit_is_not_enlarged() -> None:
    small = ImagePlacement(Matrix(4, 0, 0, 4, 0, 0))
    result = dragged(
        small, Handle(1, 1), Point(-9, -9), keeps_ratio=True, min_side=10
    )

    assert sides(frame_of(result)) == pytest.approx((4, 4))


def test_rotation_keeps_the_center(placement) -> None:
    before = center_of(placement)

    for result in (rotated(placement, 33), turned(placement, 1)):
        after = center_of(result)
        assert (after.x, after.y) == pytest.approx((before.x, before.y))


def test_a_quarter_turn_is_exact() -> None:
    result = turned(PLAIN, 1)

    assert corners(result) == (120, 180, 200, 300)
    assert turned(turned(result, 1), 2) == PLAIN


def test_flipping_mirrors_what_is_seen(placement) -> None:
    """Yatay ayna, görsel nasıl saklanmış olursa olsun sol ile sağı
    değiştirir ve görsel yerinden oynamaz."""
    frame = frame_of(placement)
    result = flipped(placement, is_horizontal=True)
    # Görselin çerçevede solda duran noktası.
    spot = placement.matrix.inverse().apply(frame.apply(Point(0.1, 0.3)))
    shown = frame.inverse().apply(result.matrix.apply(spot))

    assert (shown.x, shown.y) == pytest.approx((0.9, 0.3))
    assert corners(result) == close(placement.outline.bounds)


def test_flipping_twice_changes_nothing(placement) -> None:
    for is_horizontal in (True, False):
        twice = flipped(
            flipped(placement, is_horizontal=is_horizontal),
            is_horizontal=is_horizontal,
        )
        assert _values(twice.matrix) == pytest.approx(
            _values(placement.matrix)
        )


def test_a_typed_size_keeps_the_top_left_corner(placement) -> None:
    before = frame_of(placement).apply(Point(0, 1))
    result = frame_of(with_size(placement, 60, 90))
    after = result.apply(Point(0, 1))

    assert sides(result) == pytest.approx((60, 90))
    assert (after.x, after.y) == pytest.approx((before.x, before.y))


@pytest.mark.parametrize(
    ("mode", "size", "expected"),
    [
        (FitMode.FIT, (300, 100), (100, 220, 220, 260)),
        (FitMode.FIT, (100, 200), (140, 200, 180, 280)),
        (FitMode.FILL, (300, 100), (100, 200, 220, 280)),
        (FitMode.FILL, (100, 200), (100, 200, 220, 280)),
        (FitMode.STRETCH, (100, 200), (100, 200, 220, 280)),
    ],
)
def test_a_replacement_fits_the_old_area(mode, size, expected) -> None:
    result = replaced(PLAIN, size, mode)

    assert corners(result) == pytest.approx(expected)

    if mode is not FitMode.STRETCH:
        width, height = sides(result.matrix)
        assert width / height == pytest.approx(size[0] / size[1])


def test_a_replacement_is_upright_and_keeps_the_tilt(placement) -> None:
    """Eski görsel aynalı veya ters saklanmış olabilir; yenisi düz görünür."""
    result = replaced(placement, (120, 80), FitMode.FIT)

    assert _values(result.matrix) == pytest.approx(
        _values(frame_of(placement))
    )
    assert result.crop is None


def test_crop_window_round_trip(placement) -> None:
    window = Box(0.1, 0.2, 0.6, 0.9)
    result = with_crop_window(placement, window)

    assert result.matrix == placement.matrix
    assert crop_window(result).contains(window)
    assert window.contains(crop_window(result))


def test_a_full_window_is_not_a_crop(placement) -> None:
    assert with_crop_window(placement, Box(0, 0, 1, 1)).crop is None


def test_the_crop_window_stays_inside_the_image() -> None:
    window = Box(0.2, 0.2, 0.8, 0.8)

    assert window_dragged(window, Handle(1, 1), Point(4, 4)) == Box(
        0.2, 0.2, 1, 1
    )
    assert window_dragged(window, Handle(0, 0.5), Point(0.5, 0)) == Box(
        0.5, 0.2, 0.8, 0.8
    )
    crossed = window_dragged(window, Handle(0, 0), Point(2, 2))
    assert crossed.width > 0
    assert crossed.height > 0
    shifted = window_moved(window, 1, -0.1)
    assert (shifted.left, shifted.bottom, shifted.right, shifted.top) == close(
        Box(0.4, 0.1, 1, 0.7)
    )


@pytest.mark.parametrize(
    ("alignment", "expected"),
    [
        (Alignment.LEFT, (0, 200)),
        (Alignment.CENTER, (240, 200)),
        (Alignment.RIGHT, (480, 200)),
        (Alignment.TOP, (100, 720)),
        (Alignment.MIDDLE, (100, 360)),
        (Alignment.BOTTOM, (100, 0)),
    ],
)
def test_alignment_to_the_page(alignment, expected) -> None:
    assert corners(aligned(PLAIN, alignment, PAGE))[:2] == pytest.approx(
        expected
    )


def test_snapping_picks_the_nearest_line_within_reach() -> None:
    xs, ys = snap_lines(PLAIN.outline.bounds)
    found = snap(xs, ys, [Box(0, 0, 600, 800), Box(103, 300, 400, 320)], 5)

    assert (found.x, found.vertical) == (3, 103)
    assert (found.y, found.horizontal) == (0, None)


def test_nothing_snaps_without_guides() -> None:
    assert snap((1,), (2,), [], 5).vertical is None


def test_a_new_image_fits_on_the_page() -> None:
    assert first_size(4000, 3000, PAGE, 1) == pytest.approx((360, 270))
    assert first_size(100, 50, PAGE, 1) == pytest.approx((75, 37.5))
    assert first_size(100, 50, PAGE, 2) == pytest.approx((37.5, 18.75))
    assert corners(centered((100, 50), Point(300, 400))) == (
        250,
        375,
        350,
        425,
    )


def test_dragging_sets_the_first_size() -> None:
    start = Point(100, 500)

    assert corners(spanned(start, Point(200, 480), 2)) == (100, 450, 200, 500)
    assert corners(spanned(start, Point(50, 520), None)) == (50, 500, 100, 520)
    assert spanned(start, start, 2) is None


def test_a_copy_goes_to_the_nearest_free_place() -> None:
    page = Box(0, 0, *PAGE)
    box = Box(100, 200, 220, 280)
    right = Box(230, 200, 300, 300)

    assert free_shift(box, page, [], 10) == Point(130, 0)
    assert free_shift(box, page, [right], 10) == Point(0, -90)
    assert free_shift(page, page, [], 10) is None


def test_resolution_uses_the_whole_image() -> None:
    cropped = ImagePlacement(
        Matrix(144, 0, 0, 72, 0, 0), Box(0, 0, 0.5, 0.5)
    )

    assert resolution((400, 400), cropped, 1) == 200
    assert resolution((400, 400), cropped, 2) == 100


def test_in_space_keeps_the_crop() -> None:
    cropped = PLACEMENTS["kırpılmış"]
    result = in_space(cropped, Matrix.translation(5, 0))

    assert result.crop == cropped.crop
    assert corners(result) == corners(moved(cropped, 5, 0))
