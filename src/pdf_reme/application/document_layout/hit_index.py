"""Ekrandaki noktadaki harfler. Sayfa ızgaraya bölünür; her sorguda bütün
harflere bakılmaz."""

import math
from array import array
from collections.abc import Sequence
from statistics import median

from pdf_reme.application.document_layout.placement import (
    PlacedGlyph,
    PlacedGlyphs,
)

# Hücre kenarı, ortanca yazı boyunun katı; ekran birimi.
_CELL_SIZES = 2.0
_MIN_CELL = 8.0
# Daha çok hücreye yayılan harf ızgaraya yazılmaz, her sorguda denenir.
_MAX_CELLS = 16
# Kenardaki nokta harfin üstündedir; kayan nokta hatası için pay.
_EDGE_TOLERANCE = 1e-6


class HitIndex:
    def __init__(self, placed: PlacedGlyphs, numbers: Sequence[int]) -> None:
        self._placed = placed
        sizes = [placed[number].size for number in numbers]
        self._cell = max(
            _MIN_CELL, _CELL_SIZES * median(sizes) if sizes else 0.0
        )
        # Hücredeki harflerin `placed` içindeki sırası.
        self._cells: dict[tuple[int, int], array[int]] = {}
        self._large = array("i")

        for number in numbers:
            self._add(number, placed[number])

    def at(self, x: float, y: float) -> list[PlacedGlyph]:
        """Noktanın üstünde kaldığı harfler."""
        near = self._cells.get(
            (math.floor(x / self._cell), math.floor(y / self._cell)), ()
        )

        return [
            item
            for group in (near, self._large)
            for item in map(self._placed.__getitem__, group)
            if _covers(item, x, y)
        ]

    def _add(self, number: int, item: PlacedGlyph) -> None:
        stretch = _stretch(item)
        base_x, base_y = item.base_x * stretch, item.base_y * stretch
        xs = (0.0, base_x, item.up_x, base_x + item.up_x)
        ys = (0.0, base_y, item.up_y, base_y + item.up_y)
        columns = self._span(item.left_x + min(xs), item.left_x + max(xs))
        rows = self._span(item.left_y + min(ys), item.left_y + max(ys))

        if len(columns) * len(rows) > _MAX_CELLS:
            self._large.append(number)
            return

        for column in columns:
            for row in rows:
                self._cells.setdefault(
                    (column, row), array("i")
                ).append(number)

    def _span(self, low: float, high: float) -> range:
        return range(
            math.floor(low / self._cell), math.floor(high / self._cell) + 1
        )


def _stretch(item: PlacedGlyph) -> float:
    """Harf aralığı (Tc) de harfe aittir; aralıklı yazıda aralara tıklanır."""
    length = item.base_x * item.base_x + item.base_y * item.base_y

    if not length:
        return 1.0

    along = item.advance_x * item.base_x + item.advance_y * item.base_y

    return max(1.0, along / length)


def _covers(item: PlacedGlyph, x: float, y: float) -> bool:
    """Nokta = sol alt + s × alt kenar + t × sol kenar; eğik harfte de."""
    determinant = item.base_x * item.up_y - item.base_y * item.up_x

    if not determinant:
        return False

    x, y = x - item.left_x, y - item.left_y
    across = (x * item.up_y - y * item.up_x) / determinant
    up = (item.base_x * y - item.base_y * x) / determinant

    return (
        -_EDGE_TOLERANCE <= across <= _stretch(item) + _EDGE_TOLERANCE
        and -_EDGE_TOLERANCE <= up <= 1 + _EDGE_TOLERANCE
    )
