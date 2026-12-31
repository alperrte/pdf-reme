"""XY kesimi: sütunlar ve yatay bölümler. Yalnızca soldan sağa yazılar
içindir."""

from bisect import bisect_left
from collections.abc import Callable
from statistics import median
from typing import NamedTuple

from pdf_reme.application.document_layout.blocks import Block

# Bir parçanın düz yazı sütunu sayılması: en az bu kadar satır ve satırların
# ortanca genişliği bu kadar yazı boyu. Dar hücreler satır satır okunur.
_PROSE_LINES = 3
_PROSE_WIDTH = 8.0
# Her kesim en az bir bloğu ayırır; düşmanca bir basamak düzeninde süre
# karesel büyümesin diye derinlik sınırlıdır.
_MAX_DEPTH = 32


class _Area(NamedTuple):
    left: float
    bottom: float
    right: float
    top: float
    block: Block


_Cut = Callable[[list[_Area]], list[list[_Area]]]


def reading_order(blocks: list[Block]) -> list[Block]:
    """Bloklar aynı yazı yönünde olmalıdır."""
    ordered: list[Block] = []
    pending = [([_Area(*block.bounds(), block) for block in blocks], 0)]

    while pending:
        areas, depth = pending.pop()
        parts = _divide(areas) if depth < _MAX_DEPTH else []

        if len(parts) > 1:
            pending.extend((part, depth + 1) for part in reversed(parts))
        else:
            ordered.extend(area.block for area in sorted(areas, key=_place))

    return ordered


def _place(area: _Area) -> tuple[float, float]:
    return -area.top, area.left


def _divide(areas: list[_Area]) -> list[list[_Area]]:
    """Okunma sırasıyla parçalar; bölünemiyorsa tek parça veya boş."""
    if len(areas) < 2:
        return []

    columns = _columns(areas)

    if len(columns) > 1 and all(map(_is_prose, columns)):
        return columns

    bands = _bands(areas)

    if len(bands) > 1:
        return _regions(bands)

    return columns


def _columns(areas: list[_Area]) -> list[list[_Area]]:
    return _cut(areas, lambda area: (area.left, area.right))


def _bands(areas: list[_Area]) -> list[list[_Area]]:
    """Yukarıdan aşağıya."""
    return _cut(areas, lambda area: (-area.top, -area.bottom))


def _cut(
    areas: list[_Area], span: Callable[[_Area], tuple[float, float]]
) -> list[list[_Area]]:
    parts: list[list[_Area]] = []
    end = 0.0

    for area in sorted(areas, key=lambda item: span(item)[0]):
        low, high = span(area)

        if not parts or low >= end:
            parts.append([area])
            end = high
        else:
            parts[-1].append(area)
            end = max(end, high)

    return parts


def _regions(bands: list[list[_Area]]) -> list[list[_Area]]:
    """İki sütunlu yazının paragrafları aynı yükseklikte bitince sayfa yatay
    da kesilebilir. Sütun arasını paylaşan ardışık şeritler bu yüzden tek
    bölge sayılır."""
    regions: list[list[list[_Area]]] = []
    spans: list[tuple[float, float]] = []

    for band in bands:
        # Yerinde büyür; her şeritte kopyalamak süreyi karesel yapardı.
        _add_spans(spans, band)

        if regions and len(spans) > 1:
            regions[-1].append(band)
        else:
            regions.append([band])
            spans = []
            _add_spans(spans, band)

    parts: list[list[_Area]] = []

    for region in regions:
        merged = [area for band in region for area in band]
        columns = _columns(merged)

        if len(region) > 1 and all(map(_is_prose, columns)):
            parts.append(merged)
        else:
            parts.extend(region)

    return parts


def _add_spans(spans: list[tuple[float, float]], areas: list[_Area]) -> None:
    """Sıralı ve ayrık aralık listesine alanların genişliklerini ekler."""
    for area in areas:
        left, right = area.left, area.right
        start = bisect_left(spans, left, key=lambda span: span[1])
        stop = start

        while stop < len(spans) and spans[stop][0] < right:
            left = min(left, spans[stop][0])
            right = max(right, spans[stop][1])
            stop += 1

        spans[start:stop] = [(left, right)]


def _is_prose(areas: list[_Area]) -> bool:
    lines = [line for area in areas for line in area.block.segments]

    if len(lines) < _PROSE_LINES:
        return False

    width = median(line.end - line.start for line in lines)

    return width >= _PROSE_WIDTH * median(line.size for line in lines)
