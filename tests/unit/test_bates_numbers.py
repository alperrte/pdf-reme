"""Bates numarasının yazılışı, sayfalara dağılımı ve sayfadaki yeri."""

import pytest

from pdf_reme.application.bates.layout import (
    POINTS_PER_MM,
    TextMetrics,
    place_text,
)
from pdf_reme.application.bates.options import (
    MAX_AFFIX_LENGTH,
    WHITE,
    BatesFormat,
    BatesOptions,
    BatesPosition,
    BatesStyle,
    PageScope,
)
from pdf_reme.application.bates.plan import plan_numbers

_METRICS = TextMetrics(width=5, ascent=0.9, descent=0.2)


@pytest.mark.parametrize(
    ("number_format", "number", "expected"),
    [
        (BatesFormat("ZETA-"), 1, "ZETA-000001"),
        (BatesFormat("DOSYA-", "-2026"), 1, "DOSYA-000001-2026"),
        (BatesFormat("ABC-", "-TR", 4), 1, "ABC-0001-TR"),
        # Basamak sayısını aşan numara kesilmez.
        (BatesFormat("A", digits=3), 12345, "A12345"),
        # Birleşik yazılmış Türkçe harf tek karaktere çevrilir.
        (BatesFormat("Dag\u0306-", digits=1), 7, "Dağ-7"),
    ],
)
def test_format_text(number_format, number, expected):
    assert number_format.text(number) == expected


@pytest.mark.parametrize(
    "affix",
    [
        "A\nB",
        "\u200b",
        # Yazının yönünü değiştiren denetim karakterleri.
        "\u202e",
        "\u2067",
        # Yalnız başına birleştirme denetimi.
        "A\u200d",
        "x" * (MAX_AFFIX_LENGTH + 1),
    ],
)
def test_unprintable_affix_is_rejected(affix):
    with pytest.raises(ValueError):
        BatesFormat(prefix=affix)


@pytest.mark.parametrize(
    "values",
    [
        {"start": -1},
        {"step": 0},
        {"scope": PageScope.CUSTOM},
        {"scope": PageScope.ALL, "pages": frozenset({1})},
    ],
)
def test_invalid_options_are_rejected(values):
    with pytest.raises(ValueError):
        BatesOptions(**values)


def _ranges(page_counts, **values):
    return [
        (item.first, item.last)
        for item in plan_numbers(page_counts, BatesOptions(**values))
    ]


def test_numbers_continue_across_documents():
    assert _ranges([10, 15, 5]) == [(1, 10), (11, 25), (26, 30)]
    # Sıra değişince aralıklar da değişir.
    assert _ranges([5, 10, 15]) == [(1, 5), (6, 15), (16, 30)]


def test_numbers_restart_and_step():
    assert _ranges([3, 2], start=100, step=5) == [(100, 110), (115, 120)]
    assert _ranges([3, 2], start=100, restart_per_document=True) == [
        (100, 102),
        (100, 101),
    ]


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"scope": PageScope.ODD}, [{1: 1, 3: 2, 5: 3}, {1: 4}]),
        ({"scope": PageScope.EVEN}, [{2: 1, 4: 2}, {2: 3}]),
        (
            {"scope": PageScope.CUSTOM, "pages": frozenset({2, 4, 5})},
            [{2: 1, 4: 2, 5: 3}, {2: 4}],
        ),
        (
            {"scope": PageScope.EVEN, "count_skipped_pages": True},
            [{2: 2, 4: 4}, {2: 7}],
        ),
        (
            {"scope": PageScope.CUSTOM, "pages": frozenset({4})},
            [{4: 1}, {}],
        ),
    ],
)
def test_page_scope(values, expected):
    plan = plan_numbers([5, 2], BatesOptions(**values))

    assert [item.values for item in plan] == expected


@pytest.mark.parametrize("position", BatesPosition)
def test_nine_positions(position):
    style = BatesStyle(position, margin_x_mm=10, margin_y_mm=20, font_size=12)
    place = place_text(600, 800, _METRICS, style)
    vertical, horizontal = position.value.split("_")

    assert place.font_size == 12
    assert place.left == pytest.approx(
        {
            "left": 10 * POINTS_PER_MM,
            "center": (600 - 60) / 2,
            "right": 600 - 60 - 10 * POINTS_PER_MM,
        }[horizontal]
    )
    assert place.bottom == pytest.approx(
        {
            "bottom": 20 * POINTS_PER_MM,
            "middle": (800 - 13.2) / 2,
            "top": 800 - 13.2 - 20 * POINTS_PER_MM,
        }[vertical]
    )


@pytest.mark.parametrize("position", BatesPosition)
@pytest.mark.parametrize("background", [None, WHITE])
@pytest.mark.parametrize("size", [(600, 800), (90, 60), (10, 4)])
def test_number_never_leaves_the_page(position, background, size):
    style = BatesStyle(
        position,
        margin_x_mm=100,
        margin_y_mm=100,
        font_size=72,
        background=background,
    )
    place = place_text(*size, _METRICS, style)

    assert place.left >= 0 and place.bottom >= 0
    assert place.left + place.width <= size[0] + 1e-6
    assert place.bottom + place.height <= size[1] + 1e-6
