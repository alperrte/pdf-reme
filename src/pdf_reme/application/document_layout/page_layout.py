"""Sayfanın düzeni ve arayüzün sorduğu sorular. Noktalar ve kutular ekran
uzayındadır (`PageGeometry.to_display`)."""

import math
from array import array
from collections.abc import Callable, Iterable
from functools import cached_property
from itertools import groupby

from pdf_reme.application.document_layout.blocks import Block, build_blocks
from pdf_reme.application.document_layout.hit_index import HitIndex
from pdf_reme.application.document_layout.lines import (
    Segment,
    build_segments,
    split_words,
)
from pdf_reme.application.document_layout.model import (
    LayoutBlock,
    LayoutLine,
    LayoutWord,
)
from pdf_reme.application.document_layout.placement import (
    PlacedGlyph,
    PlacedGlyphs,
    place_glyphs,
    remove_overprints,
)
from pdf_reme.application.document_layout.reading_order import reading_order
from pdf_reme.application.document_layout.search import (
    LineText,
    normalized,
    searchable,
)
from pdf_reme.domain.document.geometry import Box, Point, Quad
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.selection import (
    TextSelection,
    glyph_key,
)
from pdf_reme.domain.document.text import Glyph

# Derece. Aynı satırın harfleri bu kadar yakın yöndedir; okuma sırasında
# birlikte kesilen satırlar ise hafif eğik taranmış gibi biraz ayrılabilir.
_LINE_ANGLE = 0.1
_FRAME_ANGLE = 2.0
# Hiçbir satırda olmayan harfin satırı.
_NO_LINE = -1
# Açı kümelerinin sınırı, sık görülen dik yönlerden uzakta dursun.
_ANGLE_SEAM = 45.0
_QUARTER_TURN = 90.0


class PageLayout:
    def __init__(
        self,
        blocks: tuple[LayoutBlock, ...],
        angles: list[float],
        placed: list[PlacedGlyph],
        hidden: list[Glyph],
    ) -> None:
        self.blocks = blocks
        # `lines` ile aynı sırada.
        self._angles = angles
        self._placed = PlacedGlyphs(placed)
        self._numbers = {
            glyph_key(item.glyph): number for number, item in enumerate(placed)
        }
        self._hidden = hidden

    @cached_property
    def lines(self) -> tuple[LayoutLine, ...]:
        return tuple(line for block in self.blocks for line in block.lines)

    @cached_property
    def words(self) -> tuple[LayoutWord, ...]:
        return tuple(word for line in self.lines for word in line.words)

    def glyph_at(self, point: Point) -> Glyph | None:
        """Noktadaki en üstteki harf; boşluk, altında harf yoksa verilir."""
        hits = self._index.at(point.x, point.y)

        if not hits:
            return None

        return max(hits, key=lambda item: (not item.is_space, item.order)).glyph

    def word_at(self, point: Point) -> TextSelection | None:
        glyph = self.glyph_at(point)

        if glyph is None:
            return None

        line, _ = self._place(glyph)
        key = glyph_key(glyph)

        return next(
            (
                TextSelection(word.glyphs)
                for word in self.lines[line].words
                if any(glyph_key(own) == key for own in word.glyphs)
            ),
            None,
        )

    def select_range(self, start: Point, end: Point) -> TextSelection | None:
        """İki noktadaki harfler ve aralarındakiler; aynı satırda değillerse
        None."""
        ends = [self.glyph_at(start), self.glyph_at(end)]

        if None in ends:
            return None

        first, last = map(self._place, ends)

        if first[0] != last[0]:
            return None

        low, high = sorted((first[1], last[1]))
        glyphs = self.lines[first[0]].glyphs[low : high + 1]
        inked = [
            at
            for at, glyph in enumerate(glyphs)
            if not self._is_space(glyph)
        ]

        if not inked:
            return None

        return TextSelection(glyphs[inked[0] : inked[-1] + 1])

    def with_word_space(self, selection: TextSelection) -> TextSelection:
        """Seçim silinince geride kalacak fazla boşlukla birlikte seçim."""
        first, last = selection.glyphs[0], selection.glyphs[-1]
        line, start = self._place(first)
        same_line, end = self._place(last)

        if line == _NO_LINE or line != same_line:
            return selection

        glyphs = self.lines[line].glyphs
        before = glyphs[start - 1] if start else None
        after = glyphs[end + 1] if end + 1 < len(glyphs) else None

        if (
            after is None
            or not self._is_space(after)
            or after.source != last.source
            or (before is not None and not self._is_space(before))
        ):
            return selection

        return TextSelection((*selection.glyphs, after))

    def _is_space(self, glyph: Glyph) -> bool:
        return self._placed[self._numbers[glyph_key(glyph)]].is_space

    def find(self, text: str) -> tuple[TextSelection, ...]:
        """Bütün geçişler; ekranda yukarıdan aşağıya, aynı yükseklikte soldan
        sağa. Geçiş tek satırın içindedir; çizilmemiş kelime arası boşlukla
        eşleşir."""
        query = normalized(text)

        if not query:
            return ()

        found = [
            (self._bounds(glyphs), glyphs)
            for line in self._texts
            for glyphs in line.matches(query)
        ]

        return tuple(TextSelection(glyphs) for glyphs in _on_screen(found))

    def has_hidden_match(self, text: str) -> bool:
        """Görünmeyen yazıda da geçiyor mu? Öyleyse dosyadaki geçiş sayısı
        ekrandakinden fazladır. Yeri olmayan yazıda satır kurulamayacağı için
        boşluklar yok sayılır ve çizim sırasına bakılır."""
        query = normalized(text).replace(" ", "")

        return bool(query) and query in self._hidden_text

    def selection_box(
        self, selection: TextSelection
    ) -> tuple[Box | Quad, ...]:
        """Her satır parçası için bir alan; dik yazıda `Box`, dönükte yazıyla
        dönen `Quad`. Görünmeyen harfin alanı yoktur."""
        shown = [
            (line, self._placed[self._numbers[glyph_key(glyph)]])
            for glyph in selection.glyphs
            if (line := self._place(glyph)[0]) != _NO_LINE
        ]

        return tuple(
            _area([item for _, item in run], self._angles[line])
            for line, run in groupby(shown, key=lambda pair: pair[0])
        )

    @cached_property
    def _index(self) -> HitIndex:
        return HitIndex(
            self._placed,
            array(
                "i",
                (
                    self._numbers[glyph_key(glyph)]
                    for line in self.lines
                    for glyph in line.glyphs
                ),
            ),
        )

    def _place(self, glyph: Glyph) -> tuple[int, int]:
        """Harfin satırı ve satırdaki sırası; satırda değilse _NO_LINE."""
        number = self._numbers.get(glyph_key(glyph))

        if number is None:
            return _NO_LINE, 0

        lines, offsets = self._places

        return lines[number], offsets[number]

    @cached_property
    def _places(self) -> tuple[array[int], array[int]]:
        lines = array("i", [_NO_LINE]) * len(self._placed)
        offsets = array("i", [0]) * len(self._placed)

        for number, line in enumerate(self.lines):
            for at, glyph in enumerate(line.glyphs):
                own = self._numbers[glyph_key(glyph)]
                lines[own], offsets[own] = number, at

        return lines, offsets

    @cached_property
    def _texts(self) -> list[LineText]:
        return [LineText(line) for line in self.lines]

    @cached_property
    def _hidden_text(self) -> str:
        return "".join(
            "".join(searchable(glyph.text).split()) for glyph in self._hidden
        )

    def _bounds(self, glyphs: Iterable[Glyph]) -> Box:
        return _box(
            [self._placed[self._numbers[glyph_key(glyph)]] for glyph in glyphs]
        )


def analyze_layout(
    content: PageContent, check_cancelled: Callable[[], None] = lambda: None
) -> PageLayout:
    visible, hidden = place_glyphs(content, check_cancelled)
    frames: list[tuple[float, list[tuple[Segment, float]], int]] = []
    kept: list[PlacedGlyph] = []

    for frame in _by_angle(visible, _FRAME_ANGLE):
        segments: list[tuple[Segment, float]] = []

        for group in _by_angle(frame, _LINE_ANGLE):
            check_cancelled()
            angle = group[0].angle
            items = remove_overprints(group)
            kept += items
            segments += [
                (segment, angle)
                for segment in build_segments(items, angle, check_cancelled)
            ]

        frames.append((frame[0].angle, segments, len(frame)))

    blocks: list[LayoutBlock] = []
    angles: list[float] = []

    # Sayfanın asıl yazısı önce, kenardaki dönük yazılar sonra.
    for _, segments, _ in sorted(
        frames, key=lambda item: (-item[2], abs(item[0]))
    ):
        angle_of = dict(segments)

        for block in reading_order(build_blocks(list(angle_of))):
            check_cancelled()
            blocks.append(_layout_block(block))
            angles += [angle_of[segment] for segment in block.segments]

    return PageLayout(tuple(blocks), angles, kept, hidden)


def _by_angle(
    items: list[PlacedGlyph], tolerance: float
) -> list[list[PlacedGlyph]]:
    """Yönü yakın harfler; her grup çizim sırasında."""
    groups: list[list[PlacedGlyph]] = []
    start = -math.inf

    for item in sorted(items, key=_turn):
        if _turn(item) - start > tolerance:
            groups.append([])
            start = _turn(item)

        groups[-1].append(item)

    for group in groups:
        group.sort(key=lambda item: item.order)

    return groups


def _turn(item: PlacedGlyph) -> float:
    return (item.angle + _ANGLE_SEAM) % 360.0


def _layout_block(block: Block) -> LayoutBlock:
    lines = []

    for segment in block.segments:
        words = tuple(
            LayoutWord(
                tuple(item.placed.glyph for item in word),
                _box([item.placed for item in word]),
            )
            for word in split_words(segment.items)
        )
        lines.append(
            LayoutLine(
                words,
                tuple(item.placed.glyph for item in segment.items),
                _box([item.placed for item in segment.items]),
            )
        )

    box = lines[0].box

    for line in lines[1:]:
        box = box.union(line.box)

    return LayoutBlock(tuple(lines), box)


def _corners(item: PlacedGlyph) -> tuple[tuple[float, float], ...]:
    x, y = item.left_x, item.left_y

    return (
        (x, y),
        (x + item.base_x, y + item.base_y),
        (x + item.base_x + item.up_x, y + item.base_y + item.up_y),
        (x + item.up_x, y + item.up_y),
    )


def _box(items: list[PlacedGlyph]) -> Box:
    xs, ys = zip(*(point for item in items for point in _corners(item)))

    return Box(min(xs), min(ys), max(xs), max(ys))


def _area(items: list[PlacedGlyph], angle: float) -> Box | Quad:
    if not math.remainder(angle, _QUARTER_TURN):
        return _box(items)

    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    us, vs = zip(
        *(
            (x * cos + y * sin, y * cos - x * sin)
            for item in items
            for x, y in _corners(item)
        )
    )

    return Quad(
        *(
            Point(u * cos - v * sin, u * sin + v * cos)
            for u, v in (
                (min(us), min(vs)),
                (max(us), min(vs)),
                (max(us), max(vs)),
                (min(us), max(vs)),
            )
        )
    )


def _on_screen(
    found: list[tuple[Box, tuple[Glyph, ...]]],
) -> list[tuple[Glyph, ...]]:
    rows: list[list[tuple[Box, tuple[Glyph, ...]]]] = []

    for item in sorted(found, key=lambda pair: -_middle(pair[0])):
        if rows and _middle(item[0]) >= rows[-1][0][0].bottom:
            rows[-1].append(item)
        else:
            rows.append([item])

    return [
        glyphs
        for row in rows
        for _, glyphs in sorted(row, key=lambda pair: pair[0].left)
    ]


def _middle(box: Box) -> float:
    return (box.bottom + box.top) / 2
