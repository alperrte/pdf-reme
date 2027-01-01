"""Bir görselin yerini, kırpmasını ve durumunu belirleyen komutlar.

Görsel çoğunlukla kendi `q … cm … Do … Q` bloğundadır. Blok başka bir şey
boyamıyorsa bütünüyle yeniden yazılabilir: görselin kendi kırpması da onunla
birlikte taşınır ve art arda yapılan değişiklikler iç içe geçmez. Bloğun
dışındaki kırpma yolu sayfanındır, yerinde kalır."""

import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field

import numpy as np

from pdf_reme.domain.document.geometry import Box, Matrix, Point, Quad
from pdf_reme.domain.document.source import ContentSpan
from pdf_reme.domain.document.text import Color, ColorSpace
from pdf_reme.domain.document.values import DocumentValueError
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.instructions import (
    Instruction,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams

SAVE, RESTORE, CONCAT, RECTANGLE = "q", "Q", "cm", "re"
OPEN_MARKS = frozenset({"BMC", "BDC"})
CLOSE_MARK = "EMC"
CLIPS = frozenset({"W", "W*"})
END_PATH = "n"
PATH_OPERATORS = frozenset({"m", "l", "c", "v", "y", "h", RECTANGLE})
# Yeri değiştirmeyen durum komutları; blokta olduğu gibi korunur.
STATE_OPERATORS = frozenset(
    {"gs", "w", "J", "j", "M", "d", "ri", "i"}
    | {"g", "G", "rg", "RG", "k", "K", "cs", "CS", "sc", "SC", "scn", "SCN"}
)
_AFTER_IMAGE = STATE_OPERATORS | {CONCAT}
# Birim kareye oranla; bundan küçük sapma yuvarlamadır.
_TOLERANCE = 1e-4
# Bir görselin çevresinde bundan çok komut varsa blok onun değildir.
_MAX_ITEMS = 64
_DECIMALS = 12
_UNIT = Box(0, 0, 1, 1)
_IDENTITY = Matrix.identity()
_CURVES = frozenset("cvy")
_COLOR_OPERATORS = {
    ColorSpace.GRAY: b"g",
    ColorSpace.RGB: b"rg",
    ColorSpace.CMYK: b"k",
}


@dataclass(frozen=True, slots=True)
class BlockClip:
    # Yolun yazıldığı uzaydan bloğun başındaki uzaya.
    matrix: Matrix
    # Yol, `W` ve `n`.
    data: bytes
    # Yol tek bir dışbükey çokgense köşeleri.
    polygon: tuple[Point, ...] | None


@dataclass(frozen=True, slots=True)
class ImageBlock:
    """Komutların birleşik içerikteki [start, end) aralığı ve sıraları."""

    start: int
    end: int
    first: int
    last: int
    # Çizim komutunun uzayından bloğun başındaki uzaya.
    local: Matrix = _IDENTITY
    states: tuple[bytes, ...] = ()
    marks: tuple[bytes, ...] = ()
    clips: tuple[BlockClip, ...] = ()

    @property
    def instructions(self) -> range:
        return range(self.first, self.last + 1)

    def outer(self, matrix: Matrix) -> Matrix:
        """Bloğun başındaki uzaydan kullanıcı uzayına; `matrix`, çizim
        komutununkidir."""
        return self.local.inverse() @ matrix

    def crop(self) -> tuple[Box | None, tuple[BlockClip, ...]] | None:
        """Görselin birim karesindeki görünen alan ve dikdörtgen olmadığı için
        alana çevrilemeyen yollar. Hiçbir yer görünmüyorsa None."""
        to_image = self.local.inverse()
        visible: Box | None = _UNIT
        others = []

        for clip in self.clips:
            matrix = clip.matrix @ to_image
            corners = clip.polygon and [
                matrix.apply(point) for point in clip.polygon
            ]

            if not corners:
                others.append(clip)
            elif (box := _aligned_box(corners)) is not None:
                visible = visible and visible.intersection(box)
            elif not _covers_unit_square(corners):
                others.append(clip)

        if visible is None or min(visible.width, visible.height) < _TOLERANCE:
            return None

        return (None if _is_unit(visible) else visible), tuple(others)


@dataclass(slots=True)
class _Level:
    """Açık bir `q`. Kendi içinde boyama yapılmışsa bloğa katılamaz."""

    start: int
    index: int
    items: list[Instruction] = field(default_factory=list)
    is_clean: bool = True

    def add(self, item: Instruction) -> None:
        self.items.append(item)
        self.is_clean &= len(self.items) <= _MAX_ITEMS


@dataclass(slots=True)
class _Pending:
    """Çizim komutu geçilmiş, kapanışı aranan blok."""

    target: int
    block: ImageBlock
    # İçten dışa.
    levels: list[tuple[_Level, ImageBlock]]


def read_blocks(
    streams: ContentStreams,
    targets: Collection[int],
    check_cancelled: Callable[[], None],
) -> Mapping[int, ImageBlock]:
    """`targets`: çizim komutlarının sıraları."""
    scanner = _BlockScanner(streams.data, frozenset(targets))
    read_instructions(
        streams, scanner.handle, ContentBudget(ContentLimits(), check_cancelled)
    )
    scanner.finish()

    return scanner.blocks


class _BlockScanner:
    def __init__(self, data: bytes, targets: frozenset[int]) -> None:
        self.blocks: dict[int, ImageBlock] = {}
        self._data = data
        self._targets = targets
        self._levels: list[_Level] = []
        self._pending: _Pending | None = None
        self._open_marks = 0

    def handle(self, item: Instruction) -> None:
        if self._pending is not None:
            self._close(item)

        if item.index in self._targets:
            self._open(item)

        self._track(item)

    def finish(self) -> None:
        if self._pending is not None:
            self.blocks[self._pending.target] = self._pending.block
            self._pending = None

    def _track(self, item: Instruction) -> None:
        operator = item.operator

        if operator == SAVE:
            if self._levels:
                # İçteki düzey bloğa katılabilir; `_open` sırasını bilir.
                self._levels[-1].add(item)

            self._levels.append(_Level(item.start, item.index))
        elif operator == RESTORE:
            if self._levels:
                self._levels.pop()

            if self._levels:
                self._levels[-1].is_clean = False
        elif self._levels:
            self._levels[-1].add(item)

            if item.index in self._targets or not _is_harmless(item):
                for level in self._levels:
                    level.is_clean = False

    def _open(self, item: Instruction) -> None:
        bare = ImageBlock(item.start, item.end, item.index, item.index)
        levels = []
        inner: list[Instruction] = []

        for level in reversed(self._levels):
            if not level.is_clean:
                break

            # Dıştaki düzeyin son kaydı, içteki düzeyi açan `q`dur.
            own = [item for item in level.items if item.operator != SAVE]
            inner = [*own, *inner]
            block = _described(self._data, level, inner)

            if block is None:
                break

            levels.append((level, block))

        self._pending = _Pending(item.index, bare, levels)
        self._open_marks = self._mark_count(0)
        self.finish_if_done()

    def finish_if_done(self) -> None:
        if self._pending is not None and not self._pending.levels:
            self.finish()

    def _mark_count(self, depth: int) -> int:
        levels = self._pending.levels if self._pending else []

        if depth >= len(levels):
            return 0

        return sum(
            item.operator in OPEN_MARKS for item in levels[depth][0].items
        )

    def _close(self, item: Instruction) -> None:
        pending = self._pending

        if item.operator == CLOSE_MARK and self._open_marks:
            self._open_marks -= 1
            return

        # Görselden sonra değişen durumu bloğun kapanışı geri alır.
        if item.operands is not None and item.operator in _AFTER_IMAGE:
            return

        if item.operator != RESTORE or self._open_marks:
            self.finish()
            return

        _, block = pending.levels.pop(0)
        pending.block = ImageBlock(
            block.start,
            item.end,
            block.first,
            item.index,
            block.local,
            block.states,
            block.marks,
            block.clips,
        )
        self._open_marks = self._mark_count(0)
        self.finish_if_done()


def _is_harmless(item: Instruction) -> bool:
    return item.operands is not None and (
        item.operator in STATE_OPERATORS
        or item.operator in PATH_OPERATORS
        or item.operator in CLIPS
        or item.operator in OPEN_MARKS
        or item.operator in {CONCAT, END_PATH}
    )


def _described(
    data: bytes, level: _Level, items: Iterable[Instruction]
) -> ImageBlock | None:
    """Düzeyin başından çizim komutuna kadarki komutlar. Yol yarım kalıyor
    veya kırpmadan bitiyorsa None."""
    matrix = _IDENTITY
    states, marks, clips = [], [], []
    path: list[Instruction] = []

    try:
        for item in items:
            operator = item.operator

            if path and operator in STATE_OPERATORS | OPEN_MARKS | {CONCAT}:
                return None

            if operator == CONCAT:
                matrix = Matrix(*item.operands) @ matrix
            elif operator in STATE_OPERATORS:
                states.append(data[item.start : item.end])
            elif operator in OPEN_MARKS:
                marks.append(data[item.start : item.end])
            else:
                path.append(item)

                if operator == END_PATH:
                    if len(path) < 3 or path[-2].operator not in CLIPS:
                        return None

                    clips.append(
                        BlockClip(
                            matrix,
                            b"\n".join(
                                data[part.start : part.end] for part in path
                            ),
                            polygon(path[:-2]),
                        )
                    )
                    path = []

        matrix.inverse()
    except (DocumentValueError, TypeError):
        return None

    if path:
        return None

    return ImageBlock(
        level.start,
        level.start,
        level.index,
        level.index,
        matrix,
        tuple(states),
        tuple(marks),
        tuple(clips),
    )


def polygon(path: list[Instruction]) -> tuple[Point, ...] | None:
    operators = "".join(item.operator for item in path)

    if operators == RECTANGLE:
        x, y, width, height = path[0].operands

        return (
            Point(x, y),
            Point(x + width, y),
            Point(x + width, y + height),
            Point(x, y + height),
        )

    if _CURVES & set(operators) or not re.fullmatch("ml{3,4}h?", operators):
        return None

    points = tuple(
        Point(*item.operands) for item in path if item.operator != "h"
    )

    if len(points) == 5 and points[0] == points[-1]:
        points = points[:-1]

    return points if len(points) == 4 and _is_convex(points) else None


def _is_convex(points: tuple[Point, ...]) -> bool:
    turns = [
        (b.x - a.x) * (c.y - b.y) - (b.y - a.y) * (c.x - b.x)
        for a, b, c in zip(
            points, points[1:] + points[:1], points[2:] + points[:2],
            strict=True,
        )
    ]

    return all(turn > 0 for turn in turns) or all(turn < 0 for turn in turns)


def _aligned_box(corners: list[Point]) -> Box | None:
    """Köşeler görselin kenarlarına paralel bir dikdörtgense kendisi."""
    bounds = Quad(*corners).bounds
    wanted = {
        (x, y) for x in (bounds.left, bounds.right)
        for y in (bounds.bottom, bounds.top)
    }
    scale = max(1.0, bounds.width, bounds.height)

    for corner in corners:
        near = min(
            wanted,
            key=lambda item: abs(item[0] - corner.x) + abs(item[1] - corner.y),
            default=None,
        )

        if near is None or (
            max(abs(near[0] - corner.x), abs(near[1] - corner.y))
            > _TOLERANCE * scale
        ):
            return None

        wanted.remove(near)

    return bounds


def _covers_unit_square(corners: list[Point]) -> bool:
    points = np.array([(point.x, point.y) for point in corners])
    sides = np.roll(points, -1, axis=0) - points
    units = np.array(((0, 0), (1, 0), (1, 1), (0, 1)), float)
    offsets = units[:, None] - points
    crosses = sides[:, 0] * offsets[..., 1] - sides[:, 1] * offsets[..., 0]
    limit = _TOLERANCE * np.linalg.norm(sides, axis=1)

    return bool((crosses >= -limit).all() or (crosses <= limit).all())


def _is_unit(box: Box) -> bool:
    return (
        max(box.left, box.bottom) <= _TOLERANCE
        and min(box.right, box.top) >= 1 - _TOLERANCE
    )


def color_command(color: Color) -> bytes:
    return numbers(color.components) + b" " + _COLOR_OPERATORS[color.space]


def block_command(
    block: ImageBlock,
    matrix: Matrix,
    clips: Iterable[BlockClip],
    crop: Box | None,
    paint: bytes,
) -> bytes:
    """Bloğun yeni hali, tek düzeyde. `matrix`, çizim komutunun uzayından
    bloğun başındaki uzayadır; `crop`, birim karedeki görünen alandır."""
    lines = [b"q", *block.states, *block.marks]

    for clip in clips:
        lines += (
            concat(clip.matrix),
            clip.data,
            concat(clip.matrix.inverse()),
        )

    lines.append(concat(matrix))

    if crop is not None:
        lines.append(
            b"%s re W n"
            % numbers((crop.left, crop.bottom, crop.width, crop.height))
        )

    lines += (paint, *([b"EMC"] * len(block.marks)), b"Q")

    return b" " + b"\n".join(lines) + b" "


def concat(matrix: Matrix) -> bytes:
    return b"%s cm" % numbers(
        (matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f)
    )


def numbers(values: Iterable[float]) -> bytes:
    """PDF üslü yazımı tanımaz. Küçük ölçekli uzaylarda yuvarlama görseli
    kaydırmasın diye ondalıklar korunur."""
    return b" ".join(
        (f"{value:.{_DECIMALS}f}".rstrip("0").rstrip(".") or "0").encode()
        for value in values
    )


def block_span(streams: ContentStreams, block: ImageBlock) -> ContentSpan:
    return streams.span(block.start, block.end)
