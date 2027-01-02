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
from pdf_reme.application.document_layout.text_search import PageText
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
_NO_WORD = -1
# Açı kümelerinin sınırı, sık görülen dik yönlerden uzakta dursun.
_ANGLE_SEAM = 45.0
_QUARTER_TURN = 90.0
# Görünmez yazı görünenden bu kadar çoksa sayfa taranmıştır ve metni odur;
# daha azı, görünen yazının altındaki kopyası olabilir.
_SCAN_SHARE = 2


class PageLayout:
    def __init__(
        self,
        blocks: tuple[LayoutBlock, ...],
        angles: list[float],
        placed: list[PlacedGlyph],
        hidden: list[Glyph],
        scanned: "PageLayout | None" = None,
    ) -> None:
        self.blocks = blocks
        # `lines` ile aynı sırada.
        self._angles = angles
        self._line_areas: dict[int, Box | Quad] = {}
        self._placed = PlacedGlyphs(placed)
        self._numbers = {
            glyph_key(item.glyph): number for number, item in enumerate(placed)
        }
        self._hidden = hidden
        # Taranmış sayfanın görünmez metni: aranır ama seçilemez.
        self._scanned = scanned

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

    def select_between(self, start: Point, end: Point) -> TextSelection | None:
        """İki nokta arasındaki harfler, okuma sırasında. Satırın veya sütunun
        dışındaki nokta en yakın harfe uyar; iki nokta da harflerin dışında
        kalıp aynı harfe uyuyorsa seçim yoktur."""
        first, last = self._nearest(start), self._nearest(end)

        if first is None or last is None:
            return None

        if first == last and not (self.glyph_at(start) or self.glyph_at(end)):
            return None

        return self._between(*sorted((first, last)))

    def word_number(self, glyph: Glyph) -> int | None:
        """Harfin sözcüğünün `words` içindeki sırası."""
        number = self._numbers.get(glyph_key(glyph))

        if number is None or self._word_numbers[number] == _NO_WORD:
            return None

        return self._word_numbers[number]

    def words_between(self, first: int, last: int) -> TextSelection | None:
        """`words` içindeki iki sözcük ve aralarındakiler."""
        low, high = sorted((first, last))

        return self._between(
            self._place(self.words[low].glyphs[0]),
            self._place(self.words[high].glyphs[-1]),
        )

    def _between(
        self, first: tuple[int, int], last: tuple[int, int]
    ) -> TextSelection | None:
        (line, low), (other, high) = first, last

        return self._selected(
            self.lines[number].glyphs[
                low if number == line else 0 : high + 1
                if number == other
                else None
            ]
            for number in range(line, other + 1)
        )

    def select_all(self) -> TextSelection | None:
        return self._selected(line.glyphs for line in self.lines)

    def line_of(self, selection: TextSelection) -> TextSelection:
        """Seçimin başladığı satırın tamamı."""
        line, _ = self._place(selection.glyphs[0])

        return (
            selection
            if line == _NO_LINE
            else TextSelection(self.lines[line].glyphs)
        )

    def lines_of(
        self, selection: TextSelection
    ) -> tuple[tuple[Glyph, ...], ...]:
        """Seçimin harfleri, bulundukları satırlara ayrılmış."""
        return tuple(
            tuple(run)
            for _, run in groupby(
                selection.glyphs, key=lambda glyph: self._place(glyph)[0]
            )
        )

    def is_on_one_line(self, selection: TextSelection) -> bool:
        first, last = selection.glyphs[0], selection.glyphs[-1]

        return self._place(first)[0] == self._place(last)[0]

    def _selected(
        self, lines: Iterable[tuple[Glyph, ...]]
    ) -> TextSelection | None:
        """Satırların başında ve sonunda çizilmiş boşluklar seçilmez."""
        found: list[Glyph] = []

        for line in lines:
            start, end = 0, len(line)

            while start < end and self._is_space(line[start]):
                start += 1

            while start < end and self._is_space(line[end - 1]):
                end -= 1

            found += line[start:end]

        return TextSelection(tuple(found)) if found else None

    def _nearest(self, point: Point) -> tuple[int, int] | None:
        """Noktaya en yakın satır ve satırdaki harf."""
        hit = self.glyph_at(point)

        if hit is not None:
            return self._place(hit)

        if not self.lines:
            return None

        block = min(
            range(len(self.blocks)),
            key=lambda number: _distance(self.blocks[number].box, point),
        )
        before = sum(len(item.lines) for item in self.blocks[:block])
        line = min(
            range(before, before + len(self.blocks[block].lines)),
            key=lambda number: self._line_distance(number, point),
        )
        glyphs = self.lines[line].glyphs
        offset = min(
            range(len(glyphs)),
            key=lambda at: _distance(self._bounds((glyphs[at],)), point),
        )

        return line, offset

    def _line_distance(self, number: int, point: Point) -> tuple[float, float]:
        """Önce satırlar arasındaki yönde: kısa satırın sonundan sonraki nokta
        alttaki uzun satırın değil o satırındır."""
        along, across = _gaps(self.lines[number].box, point)
        angle = math.radians(self._angles[number])

        if abs(math.sin(angle)) > abs(math.cos(angle)):
            along, across = across, along

        return across, along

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

    @cached_property
    def search_text(self) -> PageText:
        scanned = self._scanned.blocks if self._scanned else ()

        return PageText((*self.blocks, *scanned))

    def match_boxes(self, start: int, end: int) -> tuple[Box | Quad, ...]:
        """`search_text` içindeki geçişin alanları."""
        glyphs = self.search_text.glyphs(start, end)

        if not glyphs:
            return ()

        selection = TextSelection(glyphs)
        scanned = self._scanned

        return self.selection_box(selection) + (
            scanned.selection_box(selection) if scanned else ()
        )

    def match_selection(self, start: int, end: int) -> TextSelection | None:
        """Geçişin seçilebilir hali; görünmez metinde None."""
        glyphs = self.search_text.glyphs(start, end)

        if not glyphs or self._place(glyphs[0])[0] == _NO_LINE:
            return None

        return TextSelection(glyphs)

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
        lines = self._places[0]
        numbers = (
            number
            for glyph in selection.glyphs
            if (number := self._numbers.get(glyph_key(glyph))) is not None
            and lines[number] != _NO_LINE
        )

        return tuple(
            self._run_area(line, tuple(run))
            for line, run in groupby(numbers, key=lines.__getitem__)
        )

    def _run_area(self, line: int, numbers: tuple[int, ...]) -> Box | Quad:
        """Satırın seçilen parçasının alanı. Tamamı seçilen satırınki
        saklanır: uzun seçim her çizimde baştan ölçülmesin."""
        is_whole = len(numbers) == len(self.lines[line].glyphs)

        if is_whole and line in self._line_areas:
            return self._line_areas[line]

        area = _area(
            [self._placed[number] for number in numbers], self._angles[line]
        )

        if is_whole:
            self._line_areas[line] = area

        return area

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
    def _word_numbers(self) -> array[int]:
        numbers = array("i", [_NO_WORD]) * len(self._placed)

        for number, word in enumerate(self.words):
            for glyph in word.glyphs:
                numbers[self._numbers[glyph_key(glyph)]] = number

        return numbers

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
    visible, unseen, hidden = place_glyphs(content, check_cancelled)
    scanned = (
        _lay_out(unseen, [], check_cancelled)
        if len(unseen) > len(visible) * _SCAN_SHARE
        else None
    )

    return _lay_out(visible, hidden, check_cancelled, scanned)


def _lay_out(
    placed: list[PlacedGlyph],
    hidden: list[Glyph],
    check_cancelled: Callable[[], None],
    scanned: PageLayout | None = None,
) -> PageLayout:
    frames: list[tuple[float, list[tuple[Segment, float]], int]] = []
    kept: list[PlacedGlyph] = []

    for frame in _by_angle(placed, _FRAME_ANGLE):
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

    return PageLayout(tuple(blocks), angles, kept, hidden, scanned)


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


def _distance(box: Box, point: Point) -> float:
    return math.hypot(*_gaps(box, point))


def _gaps(box: Box, point: Point) -> tuple[float, float]:
    """Noktanın kutuya yatay ve dikey uzaklığı."""
    return (
        max(box.left - point.x, 0, point.x - box.right),
        max(box.bottom - point.y, 0, point.y - box.top),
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
