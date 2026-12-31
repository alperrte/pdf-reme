"""Alt alta, aynı boyda ve yatayda örtüşen satırlar."""

from dataclasses import dataclass, field
from itertools import pairwise

from pdf_reme.application.document_layout.lines import Segment

# Oranlar yazı boyutuna göredir.
_LINE_PITCH = 1.8
_SIZE_RATIO = 1.25
# Taban çizgileri bu kadar yakın satırlar yan yanadır.
_SAME_HEIGHT = 0.3
# Satırın okuma sırasındaki yüksekliği font ölçülerinden bağımsızdır; böylece
# sık dizilmiş satırlar arasındaki boşluk kaybolmaz.
NOMINAL_DESCENT, NOMINAL_ASCENT = 0.2, 0.8
# Açık blokların arandığı dikey şerit genişliği, ekran birimi.
_BUCKET_WIDTH = 64.0
_MAX_BUCKETS = 256
_BUCKET_GROUPS = 32


@dataclass(slots=True, eq=False)
class Block:
    segments: list[Segment] = field(default_factory=list)

    @property
    def last(self) -> Segment:
        return self.segments[-1]

    def bounds(self) -> tuple[float, float, float, float]:
        """(sol, alt, sağ, üst), yazının çerçevesinde."""
        return (
            min(line.start for line in self.segments),
            min(
                line.baseline - NOMINAL_DESCENT * line.size
                for line in self.segments
            ),
            max(line.end for line in self.segments),
            max(
                line.baseline + NOMINAL_ASCENT * line.size
                for line in self.segments
            ),
        )


def build_blocks(segments: list[Segment]) -> list[Block]:
    """Satırlar yukarıdan aşağıya işlenir."""
    blocks: list[Block] = []
    buckets: dict[int, list[Block]] = {}

    for line in sorted(segments, key=lambda item: (-item.baseline, item.start)):
        keys = _keys(line)
        near = _nearby(buckets, keys, line)
        above = [block for block in near if _continues(block.last, line)]
        forked = _forked(near, line)

        if forked is not None:
            # Aynı bloğun altında yan yana iki satır: ikisi de ayrı bloktur.
            sibling = Block([forked.segments.pop()])
            blocks.append(sibling)
            _register(buckets, _keys(sibling.last), sibling)
            above = []
        elif len(above) > 1 and _are_side_by_side(above):
            # İki sütunun altındaki tam satır ikisine de ait değildir.
            above = []

        if above:
            block = min(above, key=lambda item: item.last.baseline)
        else:
            block = Block()
            blocks.append(block)

        block.segments.append(line)
        _register(buckets, keys, block)

    return blocks


def _keys(line: Segment) -> range:
    first = int(line.start // _BUCKET_WIDTH)

    return range(
        first, min(int(line.end // _BUCKET_WIDTH), first + _MAX_BUCKETS) + 1
    )


def _nearby(
    buckets: dict[int, list[Block]], keys: range, line: Segment
) -> list[Block]:
    """Satırın üstünde veya yanında kalan açık bloklar."""
    found: dict[Block, None] = {}

    for key in keys:
        if entries := buckets.get(key):
            entries[:] = [
                block for block in entries if _is_open(block, line.baseline)
            ]
            found.update(dict.fromkeys(entries))

    return list(found)


def _register(
    buckets: dict[int, list[Block]], keys: range, block: Block
) -> None:
    for key in keys:
        entries = buckets.setdefault(key, [])

        if block not in entries:
            entries.append(block)
            del entries[:-_BUCKET_GROUPS]


def _is_open(block: Block, baseline: float) -> bool:
    limit = _LINE_PITCH * _SIZE_RATIO * block.last.size

    return block.last.baseline - baseline <= limit


def _overlaps(first: Segment, second: Segment) -> bool:
    return first.start < second.end and second.start < first.end


def _continues(above: Segment, line: Segment) -> bool:
    size = max(above.size, line.size)
    pitch = above.baseline - line.baseline

    return (
        _SAME_HEIGHT * size < pitch <= _LINE_PITCH * size
        and size <= _SIZE_RATIO * min(above.size, line.size)
        and _overlaps(above, line)
    )


def _forked(blocks: list[Block], line: Segment) -> Block | None:
    """Son satırı bu satırın yanında duran ve bir önceki satırı ikisini de
    kapsayan blok."""
    for block in blocks:
        if len(block.segments) < 2:
            continue

        sibling, parent = block.segments[-1], block.segments[-2]

        if (
            abs(sibling.baseline - line.baseline) <= _SAME_HEIGHT * line.size
            and not _overlaps(sibling, line)
            and _continues(parent, line)
        ):
            return block

    return None


def _are_side_by_side(blocks: list[Block]) -> bool:
    ordered = sorted((block.last for block in blocks), key=lambda s: s.start)

    return any(left.end <= right.start for left, right in pairwise(ordered))
