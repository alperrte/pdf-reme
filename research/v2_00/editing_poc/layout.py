"""Harflerden kelime, satır, blok, okuma sırası ve tablo adayı çıkarımı.

Buradaki her sonuç tahmindir; PDF'te kelime veya paragraf nesnesi yoktur."""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise
from statistics import median

from .matrices import IDENTITY, Box, Matrix, Point, apply
from .reader import Glyph

# Oranlar yazı boyutuna göredir.
_SPACE_GAP = 0.18
_COLUMN_GAP = 1.5
_BASELINE_DRIFT = 0.3
_LINE_PITCH = 1.8
_SIZE_RATIO = 1.25
_ANGLE_DIGITS = 1
_SNAP = 1.5
_MIN_TABLE_LINES = 3


@dataclass(frozen=True)
class TextLine:
    """`glyphs`, metnin her karakterine karşılık gelir; boşluğu PDF'te
    olmayan, aradan çıkarılmış karakterde None'dır."""

    text: str
    glyphs: tuple[Glyph | None, ...]
    size: float
    box: Box

    @property
    def words(self) -> list[tuple[str, tuple[Glyph, ...]]]:
        words: list[tuple[str, tuple[Glyph, ...]]] = []
        start = None

        for at, character in enumerate(self.text + " "):
            if not character.isspace():
                start = at if start is None else start
            elif start is not None:
                words.append((self.text[start:at], self.glyphs[start:at]))
                start = None

        return words

    def find(self, text: str) -> list[tuple[Glyph, ...]]:
        """Metnin satırdaki bütün geçişlerinin kaynak harfleri."""
        found, at = [], self.text.find(text)

        while text and at >= 0:
            glyphs = self.glyphs[at : at + len(text)]
            found.append(tuple(dict.fromkeys(g for g in glyphs if g)))
            at = self.text.find(text, at + len(text))

        return found


@dataclass(frozen=True)
class TextBlock:
    lines: tuple[TextLine, ...]
    box: Box

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


@dataclass(frozen=True)
class TableCandidate:
    columns: tuple[float, ...]
    # Yukarıdan aşağıya.
    rows: tuple[float, ...]
    cells: tuple[tuple[str, ...], ...]


def text_lines(glyphs: Iterable[Glyph]) -> list[TextLine]:
    """Aynı yönde ve taban çizgisinde duran harfler."""
    groups: dict[float, list[tuple[float, float, Glyph]]] = {}

    for glyph in glyphs:
        angle = _angle(glyph)
        cos = math.cos(math.radians(angle))
        sin = math.sin(math.radians(angle))
        x, y = glyph.quad[0]
        groups.setdefault(round(angle, _ANGLE_DIGITS), []).append(
            (x * cos + y * sin, y * cos - x * sin, glyph)
        )

    return [
        line
        for items in groups.values()
        for row in _rows(items)
        for line in _split_row(row)
    ]


def find_text(
    glyphs: Iterable[Glyph], text: str, to_display: Matrix = IDENTITY
) -> list[tuple[Glyph, ...]]:
    """Geçişler; ekranda yukarıdan aşağıya, aynı satırda soldan sağa.

    İçerik akışındaki sıra ve sayfanın kendi koordinatları kullanılmaz:
    döndürülmüş sayfada ikisi de ekrandakinden farklıdır."""
    found = [
        (Box.around(apply(to_display, *match[0].quad[at]) for at in range(4)), match)
        for line in text_lines(glyphs)
        for match in line.find(text)
        if match
    ]
    rows: list[list[tuple[Box, tuple[Glyph, ...]]]] = []

    for item in sorted(found, key=lambda pair: -_middle(pair[0])):
        if rows and _middle(item[0]) >= rows[-1][0][0].bottom:
            rows[-1].append(item)
        else:
            rows.append([item])

    return [
        match
        for row in rows
        for _, match in sorted(row, key=lambda pair: pair[0].left)
    ]


def _middle(box: Box) -> float:
    return (box.bottom + box.top) / 2


def text_blocks(lines: Iterable[TextLine]) -> list[TextBlock]:
    """Alt alta, aynı boyda ve yatayda örtüşen satırlar."""
    groups: list[list[TextLine]] = []

    for line in sorted(lines, key=lambda item: -item.box.top):
        best = min(
            (group for group in groups if _continues(group[-1], line)),
            key=lambda group: group[-1].box.bottom - line.box.bottom,
            default=None,
        )

        if best is None:
            groups.append([line])
        else:
            best.append(line)

    return [
        TextBlock(
            tuple(group),
            Box.around(
                point
                for line in group
                for point in (
                    (line.box.left, line.box.bottom),
                    (line.box.right, line.box.top),
                )
            ),
        )
        for group in groups
    ]


def reading_order(blocks: list[TextBlock]) -> list[TextBlock]:
    """XY kesimi: sayfa önce yatay, sonra dikey boşluklardan bölünür.

    Yalnızca soldan sağa yazılar içindir."""
    if len(blocks) < 2:
        return blocks

    for low, high, is_row in (("bottom", "top", True), ("left", "right", False)):
        parts = _cut(blocks, low, high)

        if len(parts) > 1:
            if is_row:
                parts.reverse()

            return [
                block for part in parts for block in reading_order(part)
            ]

    return sorted(blocks, key=lambda block: (-block.box.top, block.box.left))


def table_candidates(
    drawn: Iterable[tuple[Point, Point]], glyphs: Iterable[Glyph]
) -> list[TableCandidate]:
    """Yalnızca çizgileri çizilmiş, birleşik hücresi olmayan tek tablo."""
    horizontal, vertical = [], []

    for (x0, y0), (x1, y1) in drawn:
        if abs(y0 - y1) < _SNAP <= abs(x0 - x1):
            horizontal.append(y0)
        elif abs(x0 - x1) < _SNAP <= abs(y0 - y1):
            vertical.append(x0)

    rows = _snapped(horizontal)[::-1]
    columns = _snapped(vertical)

    if min(len(rows), len(columns)) < _MIN_TABLE_LINES:
        return []

    glyphs = list(glyphs)
    cells = tuple(
        tuple(
            _cell_text(glyphs, Box(left, bottom, right, top))
            for left, right in pairwise(columns)
        )
        for top, bottom in pairwise(rows)
    )

    return [TableCandidate(tuple(columns), tuple(rows), cells)]


def glyph_size(glyph: Glyph) -> float:
    """Ekrandaki yazı boyutu; dönüşüm harfi büyütebilir."""
    _, _, c, d, _, _ = glyph.show.matrix

    return abs(glyph.show.state.size) * math.hypot(c, d) or 1.0


def _angle(glyph: Glyph) -> float:
    a, b, _, _, _, _ = glyph.show.matrix

    return math.degrees(math.atan2(b, a))


def _baseline(item: tuple[float, float, Glyph]) -> float:
    """Üst ve alt simgeler (Ts) satırından kopmaz."""
    _, y, glyph = item
    state = glyph.show.state
    rise = state.rise / abs(state.size) if state.size else 0.0

    return y - (state.font.descent + rise) * glyph_size(glyph)


def _rows(items: list[tuple]) -> list[list[tuple]]:
    rows: list[list[tuple]] = []

    for item in sorted(items, key=lambda item: (-_baseline(item), item[0])):
        limit = _BASELINE_DRIFT * glyph_size(item[2])

        if rows and abs(_baseline(rows[-1][0]) - _baseline(item)) <= limit:
            rows[-1].append(item)
        else:
            rows.append([item])

    return rows


def _split_row(row: list[tuple]) -> list[TextLine]:
    """Geniş boşluk ayrı bir sütunu, dar boşluk kelime arasını gösterir."""
    lines, characters, glyphs, end = [], [], [], None

    for start, _, glyph in sorted(row, key=lambda item: item[0]):
        size = glyph_size(glyph)
        gap = 0.0 if end is None else start - end

        if gap > _COLUMN_GAP * size:
            lines.append(_line(characters, glyphs))
            characters, glyphs = [], []
        elif (
            gap > _SPACE_GAP * size
            and characters
            and not characters[-1].isspace()
            and not (glyph.text or "").isspace()
        ):
            characters.append(" ")
            glyphs.append(None)

        # Bir harf birden çok karakter olabilir (fi birleşmesi).
        for character in glyph.text or "\ufffd":
            characters.append(character)
            glyphs.append(glyph)

        # İlerleme harf aralığını (Tc) da içerir; aralıklı yazılmış kelime
        # harflerine bölünmez.
        a, b, _, _, _, _ = glyph.show.matrix
        end = start + glyph.advance * math.hypot(a, b)

    lines.append(_line(characters, glyphs))

    return [line for line in lines if line.text.strip()]


def _line(characters: list[str], glyphs: list[Glyph | None]) -> TextLine:
    drawn = [glyph for glyph in glyphs if glyph]

    return TextLine(
        "".join(characters),
        tuple(glyphs),
        median(glyph_size(glyph) for glyph in drawn),
        Box.around(point for glyph in drawn for point in glyph.quad),
    )


def _continues(above: TextLine, line: TextLine) -> bool:
    pitch = above.box.bottom - line.box.bottom
    ratio = max(above.size, line.size) / min(above.size, line.size)

    return (
        0 < pitch <= _LINE_PITCH * max(above.size, line.size)
        and ratio <= _SIZE_RATIO
        and above.box.overlaps_x(line.box)
    )


def _cut(blocks: list[TextBlock], low: str, high: str) -> list[list]:
    parts: list[list[TextBlock]] = []
    end = -math.inf

    for block in sorted(blocks, key=lambda item: getattr(item.box, low)):
        if getattr(block.box, low) >= end:
            parts.append([])

        parts[-1].append(block)
        end = max(end, getattr(block.box, high))

    return parts


def _snapped(values: list[float]) -> list[float]:
    result: list[float] = []

    for value in sorted(values):
        if not result or value - result[-1] > _SNAP:
            result.append(value)

    return result


def _cell_text(glyphs: list[Glyph], box: Box) -> str:
    inside = [glyph for glyph in glyphs if box.contains(*_center(glyph))]
    lines = sorted(text_lines(inside), key=lambda line: -line.box.top)

    return " ".join(line.text.strip() for line in lines)


def _center(glyph: Glyph) -> Point:
    (x0, y0), _, (x1, y1), _ = glyph.quad

    return (x0 + x1) / 2, (y0 + y1) / 2


def page_items(
    drawn: Iterable[tuple[Point, Point]], glyphs: Iterable[Glyph]
) -> list[TextBlock | TableCandidate]:
    """Bloklar okuma sırasıyla; tablonun metni yalnızca tabloda bulunur."""
    glyphs = list(glyphs)
    tables = table_candidates(drawn, glyphs)
    areas = [
        Box(table.columns[0], table.rows[-1], table.columns[-1], table.rows[0])
        for table in tables
    ]
    free = [
        glyph
        for glyph in glyphs
        if not any(area.contains(*_center(glyph)) for area in areas)
    ]
    items: list[TextBlock | TableCandidate] = [
        *reading_order(text_blocks(text_lines(free)))
    ]

    for table, area in zip(tables, areas):
        # Tablo, altında kalan ilk bloktan önce gelir.
        at = next(
            (
                index
                for index, item in enumerate(items)
                if isinstance(item, TextBlock) and item.box.top <= area.bottom
            ),
            len(items),
        )
        items.insert(at, table)

    return items
