from pathlib import Path

import pytest

from pdf_reme.application.compression.selection import (
    CompressionCandidate,
    is_within_target,
    select_candidate,
)

ORIGINAL = 100_000


def _candidate(size, severity=0.0, rasterized=False):
    return CompressionCandidate(
        Path(f"{size}-{severity}-{rasterized}.pdf"),
        size,
        severity,
        rasterized,
    )


def _raster(size, severity=0.0):
    return _candidate(size, severity, rasterized=True)


def _selected_size(candidates, target=None, original=ORIGINAL):
    selected = select_candidate(original, candidates, target)

    return None if selected is None else selected.size_bytes


@pytest.mark.parametrize(
    ("size", "target", "expected"),
    [
        (ORIGINAL - 1, 0, False),
        (ORIGINAL, ORIGINAL, True),
        (ORIGINAL, ORIGINAL + 1, True),
        (ORIGINAL + 1, ORIGINAL, False),
        (ORIGINAL, None, False),
    ],
)
def test_is_within_target(size, target, expected):
    assert is_within_target(size, target) is expected


def test_no_candidate_preserves_original():
    assert select_candidate(ORIGINAL, []) is None
    assert select_candidate(ORIGINAL, [], 50_000) is None


@pytest.mark.parametrize(
    ("original", "size", "selected"),
    [
        (ORIGINAL, 50_000, True),
        (ORIGINAL, ORIGINAL, False),
        (ORIGINAL, ORIGINAL + 1, False),
        (ORIGINAL, 99_000, True),  # tam %1
        (ORIGINAL, 98_999, True),
        (ORIGINAL, 99_001, False),
        (700, 693, True),  # 700 * 0.01 kayan noktada 7'den büyüktür
        (700, 694, False),
    ],
)
def test_savings_threshold(original, size, selected):
    result = _selected_size([_candidate(size)], original=original)

    assert result == (size if selected else None)


@pytest.mark.parametrize("rasterized", [False, True])
@pytest.mark.parametrize("target", [None, ORIGINAL * 2, 50_000])
@pytest.mark.parametrize("size", [ORIGINAL, ORIGINAL + 1])
def test_candidate_not_smaller_than_source_is_never_selected(
    size,
    target,
    rasterized,
):
    candidate = _candidate(size, rasterized=rasterized)

    assert select_candidate(ORIGINAL, [candidate], target) is None


@pytest.mark.parametrize(
    ("target", "selected"),
    [
        (99_500, True),  # yalnızca aday hedefi karşılıyor
        (99_499, False),  # aday da karşılamıyor
        (ORIGINAL, False),  # kaynak zaten karşılıyor
        (None, False),
    ],
)
def test_insignificant_gain_counts_only_when_it_reaches_target(
    target,
    selected,
):
    result = _selected_size([_candidate(99_500)], target)

    assert result == (99_500 if selected else None)


@pytest.mark.parametrize(
    ("candidates", "expected"),
    [
        # Küçük olan değil, en az kayıplı olan seçilir.
        ([_candidate(40_000, 2.0), _candidate(60_000, 1.0)], 60_000),
        ([_candidate(60_000, 1.0), _candidate(50_000, 1.0)], 50_000),
        ([_raster(20_000), _candidate(90_000, 5.0)], 90_000),
        ([_raster(20_000), _candidate(ORIGINAL, 0.0)], 20_000),
        ([_raster(30_000, 2.0), _raster(40_000, 1.0)], 40_000),
    ],
)
def test_without_target_least_lossy_is_selected(candidates, expected):
    assert _selected_size(candidates) == expected


@pytest.mark.parametrize(
    ("candidates", "expected"),
    [
        ([_candidate(30_000, 2.0), _candidate(45_000, 1.0)], 45_000),
        # Hedefi karşılamayan daha az kayıplı aday elenir.
        ([_candidate(70_000, 0.0), _candidate(45_000, 3.0)], 45_000),
        ([_candidate(50_000, 1.0), _candidate(40_000, 1.0)], 40_000),
        ([_raster(10_000, 0.0), _candidate(50_000, 9.0)], 50_000),
        ([_raster(10_000), _candidate(60_000)], 10_000),
        ([_raster(20_000, 2.0), _raster(40_000, 1.0)], 40_000),
    ],
)
def test_target_reaching_candidates_are_preferred(candidates, expected):
    assert _selected_size(candidates, 50_000) == expected


@pytest.mark.parametrize(
    ("candidates", "expected"),
    [
        ([_candidate(70_000, 1.0), _candidate(60_000, 2.0)], 60_000),
        ([_candidate(60_000), _raster(54_001)], 60_000),
        ([_candidate(60_000), _raster(54_000)], 54_000),  # tam %10
        ([_candidate(60_000), _raster(30_000)], 30_000),
        ([_raster(70_000), _raster(60_000)], 60_000),
        ([_candidate(ORIGINAL), _raster(99_000)], 99_000),
        ([_candidate(99_500), _raster(95_000)], 95_000),
        ([_candidate(99_500), _raster(99_200)], None),
    ],
)
def test_unreachable_target_selects_smallest_and_limits_raster(
    candidates,
    expected,
):
    assert _selected_size(candidates, 1_000) == expected
