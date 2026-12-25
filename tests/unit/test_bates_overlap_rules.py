"""Çakışma özeti, konum önerisi ve sayfayla büyüyen numara."""

import pytest

from pdf_reme.application.bates.layout import TextMetrics, place_text
from pdf_reme.application.bates.options import BatesPosition, BatesStyle
from pdf_reme.application.bates.overlap import (
    alternatives,
    choose_position,
    summarize,
)

_ALL = frozenset(BatesPosition)
_RIGHT, _CENTER = BatesPosition.BOTTOM_RIGHT, BatesPosition.BOTTOM_CENTER


def test_nearest_position_on_the_same_edge_comes_first():
    order = alternatives(_RIGHT)

    assert order[:2] == [_CENTER, BatesPosition.MIDDLE_RIGHT]
    assert order[-1] is BatesPosition.TOP_LEFT
    assert _RIGHT not in order and BatesPosition.MIDDLE_CENTER not in order
    assert len(order) == 7


@pytest.mark.parametrize(
    ("free", "expected"),
    [
        # Seçilen konum boşsa hiç değişmez.
        (_ALL, _RIGHT),
        (_ALL - {_RIGHT}, _CENTER),
        ({BatesPosition.TOP_LEFT, BatesPosition.TOP_RIGHT}, BatesPosition.TOP_RIGHT),
        # Sayfanın ortası yazının üstüdür; boş olsa da önerilmez.
        ({BatesPosition.MIDDLE_CENTER}, _RIGHT),
        ((), _RIGHT),
    ],
)
def test_choose_position(free, expected):
    assert choose_position(_RIGHT, frozenset(free)) is expected


def test_summary_suggests_the_position_with_fewest_overlaps():
    report = summarize(
        _RIGHT,
        [
            _ALL,
            _ALL - {_RIGHT, _CENTER},
            _ALL - {_RIGHT, BatesPosition.MIDDLE_RIGHT},
            frozenset(),
            None,
        ],
    )

    assert (report.page_count, report.unread) == (5, 1)
    assert (report.overlapping, report.movable) == (3, 2)
    assert report.suggestion is BatesPosition.BOTTOM_LEFT
    assert report.suggestion_overlapping == 1


@pytest.mark.parametrize("pages", [[], [None], [_ALL], [frozenset()]])
def test_no_suggestion_when_nothing_would_improve(pages):
    report = summarize(_RIGHT, pages)

    assert report.suggestion is None and report.suggestion_overlapping == 0
    assert report.movable == 0


@pytest.mark.parametrize(
    ("size", "factor"),
    # A4, küçük sayfa, A3, yatay A0 çizim ve uzun şerit.
    [
        ((595.28, 841.89), 1),
        ((300, 400), 1),
        ((841.89, 1190.55), 1.414),
        ((3370.39, 2383.94), 4.005),
        ((595.28, 9000), 1),
    ],
)
def test_number_grows_with_the_short_side_only_when_asked(size, factor):
    metrics = TextMetrics(5, 0.9, 0.2)
    plain = place_text(*size, metrics, BatesStyle())
    scaled = place_text(*size, metrics, BatesStyle(scale_with_page=True))

    assert plain.font_size == BatesStyle().font_size
    assert scaled.font_size == pytest.approx(plain.font_size * factor, rel=0.01)
    assert scaled.bottom == pytest.approx(plain.bottom * factor, rel=0.01)
    assert size[0] - scaled.left - scaled.width == pytest.approx(
        (size[0] - plain.left - plain.width) * factor, rel=0.01
    )
