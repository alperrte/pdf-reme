"""Beklenen koordinatlar elle hesaplanmıştır; modelin kendi tersiyle
üretilmez."""

import math
from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from pdf_reme.domain.document.geometry import Box, Matrix, Point, Quad
from pdf_reme.domain.document.page_geometry import PageGeometry
from pdf_reme.domain.document.values import DocumentValueError


def near(point, x, y):
    return (point.x, point.y) == pytest.approx((x, y), abs=1e-9)


def test_composition_applies_the_left_matrix_first():
    move, grow = Matrix.translation(10, 0), Matrix.scaling(2, 3)

    assert (move @ grow).apply(Point(1, 1)) == Point(22, 3)
    assert (grow @ move).apply(Point(1, 1)) == Point(12, 3)


def test_composition_is_associative_and_has_an_identity():
    first = Matrix(1, 2, 3, 4, 5, 6)
    second, third = Matrix(0, 1, -1, 0, 7, 0), Matrix.scaling(2, 5)

    assert (first @ second) @ third == first @ (second @ third)
    assert first @ Matrix.identity() == first == Matrix.identity() @ first


def test_operands_follow_the_pdf_order():
    # ISO 32000 8.3.4: x' = ax + cy + e, y' = bx + dy + f
    assert Matrix(2, 3, 5, 7, 11, 13).apply(Point(1, 10)) == Point(63, 86)


@pytest.mark.parametrize(
    ("degrees", "x", "y"),
    [
        (0, 1, 0),
        (90, 0, 1),
        (180, -1, 0),
        (270, 0, -1),
        (-90, 0, -1),
        (30, math.sqrt(3) / 2, 0.5),
    ],
)
def test_positive_rotation_is_counterclockwise(degrees, x, y):
    assert near(Matrix.rotation(degrees).apply(Point(1, 0)), x, y)


def test_inverse_of_a_known_matrix():
    # Determinant 10; ters elle hesaplandı.
    assert Matrix(4, 2, 3, 4, 10, 20).inverse() == Matrix(
        0.4, -0.2, -0.3, 0.4, 2, -6
    )


@pytest.mark.parametrize(
    "matrix",
    [
        Matrix(0, 0, 0, 0, 5, 5),
        Matrix(1, 2, 2, 4, 0, 0),
        Matrix.scaling(1, 0),
        # Yuvarlama yüzünden determinantı tam sıfır çıkmaz.
        Matrix(0.1, 0.3, 0.2, 0.6000000000000001, 0, 0),
    ],
)
def test_singular_matrix_has_no_inverse(matrix):
    with pytest.raises(DocumentValueError):
        matrix.inverse()


def test_tiny_but_valid_scale_is_not_singular():
    assert Matrix.scaling(1e-9, 1e-9).inverse().a == pytest.approx(1e9)


@pytest.mark.parametrize(
    "value",
    [
        math.nan,
        math.inf,
        -math.inf,
        "x",
        "3.5",
        bytearray(b"3"),
        True,
        None,
        10**400,
    ],
)
def test_only_finite_numbers_enter_the_model(value):
    with pytest.raises(DocumentValueError):
        Point(value, 0)

    with pytest.raises(DocumentValueError):
        Matrix(1, 0, 0, 1, value, 0)

    with pytest.raises(DocumentValueError):
        Box(0, 0, value, 1)


def test_overflow_during_calculation_is_refused():
    huge = Matrix.scaling(1e200, 1e200)

    with pytest.raises(DocumentValueError):
        _ = huge @ huge


def test_box_too_large_to_measure_is_refused():
    with pytest.raises(DocumentValueError):
        Box(-1e308, 0, 1e308, 1)


def test_pdf_library_numbers_become_plain_floats():
    point = Point(Decimal("1.5"), 2)

    assert point == Point(1.5, 2.0)
    assert (type(point.x), type(point.y)) == (float, float)


def test_box_with_negative_coordinates():
    box = Box(-20, -10, -5, 30)

    assert (box.width, box.height) == (15, 40)
    assert box.contains(Point(-20, 30))
    assert not box.contains(Point(-4.9, 0))


def test_inverted_box_is_refused_but_any_two_corners_are_accepted():
    with pytest.raises(DocumentValueError):
        Box(10, 0, 0, 10)

    assert Box.from_corners(Point(10, 0), Point(0, 20)) == Box(0, 0, 10, 20)


def test_box_intersection_and_union():
    first = Box(0, 0, 10, 10)

    assert first.intersection(Box(5, -5, 20, 8)) == Box(5, 0, 10, 8)
    assert first.intersection(Box(11, 0, 20, 10)) is None
    assert first.intersection(Box(10, 0, 20, 10)) == Box(10, 0, 10, 10)
    assert first.union(Box(-5, 5, 2, 20)) == Box(-5, 0, 10, 20)


def test_containment_tolerates_only_floating_point_noise():
    box = Box(0, 0, 0.3, 1)

    assert box.contains(Box(0, 0, 0.1 + 0.2, 1))
    assert not Box(1, 1, 2, 2).contains(Box(0, 0, 3, 3))


@pytest.mark.parametrize(
    "outside",
    [
        Box(-0.00001, 0, 1, 1),
        Box(0, -0.00001, 1, 1),
        Box(0, 0, 1.00001, 1),
        Box(0, 0, 1, 1.00001),
    ],
)
def test_containment_checks_every_side(outside):
    assert not Box(0, 0, 1, 1).contains(outside)


def test_rotated_box_becomes_a_quad_not_a_larger_box():
    quad = Box(0, 0, 2, 1).transformed(Matrix.rotation(45))
    half = math.sqrt(0.5)

    assert near(quad.bottom_left, 0, 0)
    assert near(quad.bottom_right, 2 * half, 2 * half)
    assert near(quad.top_right, half, 3 * half)
    assert near(quad.top_left, -half, half)
    assert quad.bounds.width * quad.bounds.height == pytest.approx(4.5)


def test_quad_keeps_the_direction_of_the_content():
    quad = Box(0, 0, 10, 2).transformed(Matrix(-1, 0, 0, -1, 100, 50))

    assert quad.bottom_left == Point(100, 50)
    assert quad.top_right == Point(90, 48)
    assert quad.bounds == Box(90, 48, 100, 50)


def test_skewed_quad_and_its_transformation():
    # İtalik taklidi: üst kenar yüksekliğin 0,2 katı sağa kayar.
    quad = Box(0, 0, 10, 10).transformed(Matrix(1, 0, 0.2, 1, 0, 0))

    assert quad == Quad(Point(0, 0), Point(10, 0), Point(12, 10), Point(2, 10))
    assert quad.transformed(Matrix.translation(5, -5)).bounds == Box(
        5, -5, 17, 5
    )


def test_quad_accepts_only_points():
    with pytest.raises(DocumentValueError):
        Quad([0, 0], Point(1, 0), Point(1, 1), Point(0, 1))


def test_geometry_is_immutable():
    with pytest.raises(FrozenInstanceError):
        Box(0, 0, 1, 1).left = 5

    with pytest.raises(FrozenInstanceError):
        Matrix.identity().a = 5


# Görünen alan (100, 50)-(300, 450): 200 × 400.
MEDIA, CROP = Box(0, 0, 600, 800), Box(100, 50, 300, 450)


@pytest.mark.parametrize(
    ("rotation", "size", "corner", "inside"),
    [
        # Sol alt köşe ve ondan (10, 20) içerideki nokta nerede görünür?
        (0, (200, 400), (0, 0), (10, 20)),
        (90, (400, 200), (0, 200), (20, 190)),
        (180, (200, 400), (200, 400), (190, 380)),
        (270, (400, 200), (400, 0), (380, 10)),
    ],
)
def test_display_space_of_a_cropped_rotated_page(
    rotation, size, corner, inside
):
    page = PageGeometry(MEDIA, CROP, rotation)

    assert page.display_size == size
    assert page.to_display.apply(Point(100, 50)) == Point(*corner)
    assert page.to_display.apply(Point(110, 70)) == Point(*inside)


@pytest.mark.parametrize(
    ("rotation", "size", "pixel"),
    [
        # Aynı nokta, 2 kat büyük görüntüde, sol üstten.
        (0, (400, 800), (20, 760)),
        (90, (800, 400), (40, 20)),
        (180, (400, 800), (380, 40)),
        (270, (800, 400), (760, 380)),
    ],
)
def test_image_space_starts_at_the_top_left(rotation, size, pixel):
    to_image = PageGeometry(MEDIA, CROP, rotation).to_image(*size)

    assert near(to_image.apply(Point(110, 70)), *pixel)
    assert near(to_image.inverse().apply(Point(*pixel)), 110, 70)


def test_user_unit_changes_only_the_physical_size():
    page = PageGeometry(MEDIA, CROP, 90, 2.5)

    assert page.display_size == (400, 200)
    assert page.physical_size == (1000, 500)
    assert page.to_display == PageGeometry(MEDIA, CROP, 90).to_display


def test_visible_area_never_leaves_the_media_box():
    page = PageGeometry(Box(-50, -50, 50, 50), Box(-100, 0, 20, 500))

    assert page.visible_box == Box(-50, 0, 20, 50)
    assert page.to_display.apply(Point(-50, 0)) == Point(0, 0)


@pytest.mark.parametrize(
    "arguments",
    [
        (MEDIA, Box(700, 0, 900, 100)),
        (MEDIA, Box(600, 0, 700, 100)),
        (None, CROP),
        (MEDIA, (100, 50, 300, 450)),
        (MEDIA, CROP, 45),
        (MEDIA, CROP, -90),
        (MEDIA, CROP, 360),
        (MEDIA, CROP, 0, 0),
        (MEDIA, CROP, 0, -1),
        (MEDIA, CROP, 0, math.nan),
        (MEDIA, CROP, 0, 1e307),
    ],
)
def test_impossible_page_is_refused(arguments):
    with pytest.raises(DocumentValueError):
        PageGeometry(*arguments)


@pytest.mark.parametrize("size", [(0, 10), (10, -1)])
def test_empty_image_is_refused(size):
    with pytest.raises(DocumentValueError):
        PageGeometry(MEDIA, CROP).to_image(*size)
