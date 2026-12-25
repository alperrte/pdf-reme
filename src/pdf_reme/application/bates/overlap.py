"""Numaranın sayfadaki içeriğin üstüne gelmesi ve boş konum seçimi."""

from collections.abc import Sequence
from dataclasses import dataclass

from pdf_reme.application.bates.options import BatesPosition

_ROWS = ("top", "middle", "bottom")
_COLUMNS = ("left", "center", "right")


@dataclass(frozen=True)
class OverlapReport:
    """Numaralanacak sayfaların seçili konuma göre durumu."""

    page_count: int
    # İçeriği okunamayan sayfalar; aşağıdaki sayılara girmez.
    unread: int
    overlapping: int
    # Çakışan sayfalardan boş bir konumu olanlar.
    movable: int
    # Seçiliden daha az sayfada çakışan konum ve oradaki çakışma sayısı.
    suggestion: BatesPosition | None
    suggestion_overlapping: int


def alternatives(position: BatesPosition) -> list[BatesPosition]:
    """Öteki konumlar, yakından uzağa. Aynı uzaklıkta aynı kenardaki önce
    gelir; numara sayfanın ortasına önerilmez."""

    def distance(other: BatesPosition) -> tuple[int, int]:
        row, column = _cell(position)
        other_row, other_column = _cell(other)
        rows, columns = abs(row - other_row), abs(column - other_column)

        return rows + columns, rows

    return sorted(
        (
            other
            for other in BatesPosition
            if other not in (position, BatesPosition.MIDDLE_CENTER)
        ),
        key=distance,
    )


def choose_position(
    position: BatesPosition,
    free: frozenset[BatesPosition],
) -> BatesPosition:
    """Seçili konum doluysa en yakın boş konum; o da yoksa seçili konum."""
    if position in free:
        return position

    return next(
        (other for other in alternatives(position) if other in free), position
    )


def summarize(
    position: BatesPosition,
    free_positions: Sequence[frozenset[BatesPosition] | None],
) -> OverlapReport:
    """`free_positions`: her sayfanın boş konumları; okunamadıysa None."""
    pages = [free for free in free_positions if free is not None]
    occupied = [free for free in pages if position not in free]
    counts = {
        other: sum(other not in free for free in pages)
        for other in alternatives(position)
    }
    best = min(counts, key=counts.__getitem__)

    if counts[best] >= len(occupied):
        best = None

    return OverlapReport(
        page_count=len(free_positions),
        unread=len(free_positions) - len(pages),
        overlapping=len(occupied),
        movable=sum(
            choose_position(position, free) != position for free in occupied
        ),
        suggestion=best,
        suggestion_overlapping=counts[best] if best else 0,
    )


def _cell(position: BatesPosition) -> tuple[int, int]:
    row, column = position.value.split("_")

    return _ROWS.index(row), _COLUMNS.index(column)
