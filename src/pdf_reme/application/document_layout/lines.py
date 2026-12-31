"""Aynı yöndeki harflerden satırlar ve kelimeler.

Bütün ölçüler yazının kendi çerçevesindedir: `u` taban çizgisi boyunca,
`v` ona dik ve yukarı."""

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import pairwise
from statistics import median
from typing import NamedTuple

from pdf_reme.application.document_layout.placement import PlacedGlyph

# Oranlar yazı boyutuna göredir.
_SPACE_GAP = 0.18
# Çizilmiş boşluk, harfler arasında gerçekten yer açıyorsa kelime ayırır.
_DRAWN_SPACE_GAP = 0.05
_COLUMN_GAP = 1.5
_BASELINE_DRIFT = 0.3
# Sütun arası `_COLUMN_GAP` değerinden dar olabilir. O zaman komşu satırlarda da
# aynı yerde iki uzun metnin arası boşsa veya komşu satırlar boşluğun bittiği
# yerde başlıyorsa sütun sayılır. İki yana yaslı metinde komşular orayı kapatır.
_GUTTER_GAP = 0.8
_GUTTER_OVERLAP = 0.5
_GUTTER_SIDE = 6.0
# Daha kısa sol parça liste imi veya numara olabilir; metninden ayrılmaz.
_COLUMN_SIDE = 2.0
_COLUMN_EDGE_DRIFT = 0.15
_GUTTER_ROWS = 3
_GUTTER_SCAN = 8
# Üst ve alt simge: küçük, kısa ve büyük satırın hemen yanında.
_SCRIPT_SIZE = 0.8
_SCRIPT_BELOW = 0.35
_SCRIPT_ABOVE = 0.65
_SCRIPT_REACH = 0.3
_SCRIPT_LENGTH = 8.0
# Düşmanca bir sayfada aynı yükseklikteki binlerce parçaya bakılmaz.
_SCRIPT_CANDIDATES = 64


class Item(NamedTuple):
    u: float
    # Harfin ve harf aralığının bittiği yer.
    end: float
    # Üst ve alt simge yükseltmesi (Ts) çıkarılmıştır.
    baseline: float
    size: float
    placed: PlacedGlyph


@dataclass(frozen=True, slots=True, eq=False)
class Segment:
    """Satır adayı. `items` u sırasındadır; baştaki ve sondaki boşluklar
    atılmıştır."""

    items: list[Item]
    start: float
    end: float
    baseline: float
    size: float


class _Row(NamedTuple):
    """Kesintisiz metin parçaları: sütun arası aramak için."""

    starts: list[float]
    runs: list[tuple[float, float]]
    # İki yanı da uzun metin olan boşluklar.
    gaps: list[tuple[float, float]]
    # Satırı bölmeye aday olanlar.
    narrow: list[tuple[float, float]]
    # Satırın ve geniş boşluktan sonraki parçaların başı. Seyrek yaslanmış
    # metinde her kelime ayrı parçadır; onların başı sütun kenarı değildir.
    edges: list[float]


def build_segments(
    items: list[PlacedGlyph],
    angle: float,
    check_cancelled: Callable[[], None],
) -> list[Segment]:
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    rows = [
        sorted(row, key=_along)
        for row in _rows([_project(item, cos, sin) for item in items])
    ]
    check_cancelled()
    gutters = _gutters([_measure(row) for row in rows])
    check_cancelled()
    segments = [
        segment
        for row, breaks in zip(rows, gutters, strict=True)
        for part in _split_row(row, breaks)
        if (segment := _segment(part))
    ]

    return _attach_scripts(segments)


def _project(item: PlacedGlyph, cos: float, sin: float) -> Item:
    u = item.x * cos + item.y * sin
    advance = item.advance_x * cos + item.advance_y * sin
    width = item.base_x * cos + item.base_y * sin
    style = item.glyph.style
    rise = style.rise / abs(style.size) * item.size if style.size else 0.0

    return Item(
        u,
        u + max(advance, width, 0.0),
        item.y * cos - item.x * sin - rise,
        item.size,
        item,
    )


def _along(item: Item) -> tuple[float, int]:
    return item.u, item.placed.order


def _rows(items: list[Item]) -> list[list[Item]]:
    rows: list[list[Item]] = []

    for item in sorted(items, key=lambda item: (-item.baseline, item.u)):
        limit = _BASELINE_DRIFT * item.size

        if rows and rows[-1][0].baseline - item.baseline <= limit:
            rows[-1].append(item)
        else:
            rows.append([item])

    return rows


def _measure(row: list[Item]) -> _Row:
    runs: list[list[float]] = []
    sizes: list[float] = []

    for item in row:
        if item.placed.is_space:
            continue

        if runs and item.u - runs[-1][1] < _GUTTER_GAP * item.size:
            runs[-1][1] = max(runs[-1][1], item.end)
        else:
            runs.append([item.u, item.end])
            sizes.append(item.size)

    gaps, narrow = [], []
    edges = [run[0] for run in runs[:1]]

    for (left, left_size), (right, size) in pairwise(
        zip(runs, sizes, strict=True)
    ):
        gap = (left[1], right[0])
        # Yan başlık ile manşet gibi iki yanın yazı boyutu farklı olabilir.
        left_side = (left[1] - left[0]) / left_size

        if min(left_side, (right[1] - right[0]) / size) >= _GUTTER_SIDE:
            gaps.append(gap)

        if gap[1] - gap[0] > _COLUMN_GAP * size:
            edges.append(gap[1])
        elif left_side >= _COLUMN_SIDE:
            narrow.append(gap)

    return _Row(
        [run[0] for run in runs],
        [(start, end) for start, end in runs],
        gaps,
        narrow,
        edges,
    )


def _gutters(rows: list[_Row]) -> list[list[float]]:
    """Her satır için bölüneceği u konumları."""
    breaks: list[list[float]] = []

    for index, row in enumerate(rows):
        found = []

        for low, high in row.narrow:
            support = 1 + sum(
                _support(rows, index, step, low, high) for step in (-1, 1)
            )

            if support >= _GUTTER_ROWS:
                found.append(high)

        breaks.append(found)

    return breaks


def _support(
    rows: list[_Row], index: int, step: int, low: float, high: float
) -> int:
    """Bu yöndeki komşulardan kaçı sütun arasını gösteriyor; boşluğu metnin
    kapattığı ilk satırda durulur."""
    drift = (high - low) * _COLUMN_EDGE_DRIFT
    margin = (high - low) * _GUTTER_OVERLAP / 2
    edge = high
    low, high = low + margin, high - margin
    count = 0

    for distance in range(1, _GUTTER_SCAN + 1):
        at = index + step * distance

        if not 0 <= at < len(rows):
            break

        row = rows[at]

        if any(left <= low and right >= high for left, right in row.gaps):
            count += 1
        elif _is_covered(row, low, high):
            break
        elif _has_edge(row, edge, drift):
            count += 1

    return count


def _has_edge(row: _Row, edge: float, drift: float) -> bool:
    at = bisect_left(row.edges, edge - drift)

    return at < len(row.edges) and row.edges[at] <= edge + drift


def _is_covered(row: _Row, low: float, high: float) -> bool:
    at = bisect_right(row.starts, low) - 1

    return at >= 0 and row.runs[at][1] >= high


def _split_row(row: list[Item], breaks: list[float]) -> Iterator[list[Item]]:
    """Geniş boşluk ve bulunan sütun arası ayrı satır demektir. Çizilmiş boşluk
    karakteri sütun arasını daraltmaz."""
    part: list[Item] = []
    end = -math.inf
    pending = list(reversed(breaks))

    for item in row:
        if item.placed.is_space:
            part.append(item)
            continue

        at_gutter = False

        while pending and item.u >= pending[-1]:
            pending.pop()
            at_gutter = True

        if part and (at_gutter or item.u - end > _COLUMN_GAP * item.size):
            yield part
            part = []
            end = -math.inf

        part.append(item)
        end = max(end, item.end)

    if part:
        yield part


def _segment(items: list[Item]) -> Segment | None:
    inked = [
        index for index, item in enumerate(items) if not item.placed.is_space
    ]

    if not inked:
        return None

    items = items[inked[0] : inked[-1] + 1]
    size = median(item.size for item in items if not item.placed.is_space)
    main = [item.baseline for item in items if item.size >= size]

    return Segment(
        items,
        items[0].u,
        max(item.end for item in items),
        median(main),
        size,
    )


def _attach_scripts(segments: list[Segment]) -> list[Segment]:
    """`Ts` yerine konum komutuyla yazılmış üst ve alt simgeler satırına
    eklenir."""
    order = sorted(range(len(segments)), key=lambda at: segments[at].baseline)
    baselines = [segments[at].baseline for at in order]
    merged: dict[int, list[Item]] = {}
    absorbed: set[int] = set()

    for index in sorted(
        range(len(segments)), key=lambda at: segments[at].size
    ):
        script = segments[index]

        if script.end - script.start > _SCRIPT_LENGTH * script.size:
            continue

        reach = script.size / _SCRIPT_SIZE
        low = bisect_left(baselines, script.baseline - reach)
        high = bisect_right(baselines, script.baseline + reach)
        hosts = [
            at
            for at in order[low : min(high, low + _SCRIPT_CANDIDATES)]
            if at not in absorbed and _is_host(segments[at], script)
        ]

        if not hosts:
            continue

        host = min(
            hosts,
            key=lambda at: abs(segments[at].baseline - script.baseline),
        )
        absorbed.add(index)
        merged.setdefault(host, []).extend(
            [*script.items, *merged.pop(index, [])]
        )

    result = []

    for index, segment in enumerate(segments):
        if index in absorbed:
            continue

        if extra := merged.get(index):
            items = sorted([*segment.items, *extra], key=_along)
            segment = Segment(
                items,
                items[0].u,
                max(item.end for item in items),
                segment.baseline,
                segment.size,
            )

        result.append(segment)

    return result


def _is_host(host: Segment, script: Segment) -> bool:
    if script.size > _SCRIPT_SIZE * host.size:
        return False

    offset = script.baseline - host.baseline
    reach = _SCRIPT_REACH * host.size

    if not -_SCRIPT_BELOW * host.size <= offset <= _SCRIPT_ABOVE * host.size:
        return False

    if script.start > host.end + reach or script.end < host.start - reach:
        return False

    # Büyük satırın harflerinin üstüne binen metin simge değildir.
    at = bisect_left(host.items, script.start - host.size, key=lambda i: i.u)

    while at < len(host.items) and host.items[at].u < script.end:
        item = host.items[at]

        if (
            not item.placed.is_space
            and script.start < (item.u + item.end) / 2 < script.end
        ):
            return False

        at += 1

    return True


def split_words(items: list[Item]) -> list[list[Item]]:
    words: list[list[Item]] = []
    end = 0.0
    is_spaced = False

    for item in items:
        if item.placed.is_space:
            is_spaced = True
            continue

        if words:
            limit = max(item.size, words[-1][-1].size)
            gap = item.u - end

        if not words or gap > limit * _SPACE_GAP or (
            is_spaced and gap > limit * _DRAWN_SPACE_GAP
        ):
            words.append([item])
            end = item.end
        else:
            words[-1].append(item)
            end = max(end, item.end)

        is_spaced = False

    return words
