"""Düzenlemeden sonra hiçbir komutun çizmediği görsel ve formlar.

Silinen veya değiştirilen görsel sözlükte kalsaydı verisi çıktıya da yazılırdı.
Yalnızca bütün içerik okunabiliyorsa ve sözlüğü kullanan başka bir içerik yoksa
bir ad kullanılmıyor sayılır."""

from collections.abc import Callable, Iterator

from pikepdf import Dictionary, Object, Stream

from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimitError,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.instructions import (
    Instruction,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams

_DRAW = "Do"
_RESOURCES, _XOBJECT = "/Resources", "/XObject"


def unused_objects(
    resources: Object | None,
    streams: ContentStreams,
    check_cancelled: Callable[[], None],
) -> frozenset[str]:
    """`resources` sözlüğünün, `streams` içeriğinde çizilmeyen `/XObject`
    adları."""
    drawn: set[object] = set()
    is_known = True

    def note(instruction: Instruction) -> None:
        nonlocal is_known

        if instruction.operator == _DRAW:
            if instruction.operands is None or len(instruction.operands) != 1:
                is_known = False
            else:
                drawn.update(instruction.operands)

    try:
        is_known &= read_instructions(
            streams, note, ContentBudget(ContentLimits(), check_cancelled)
        )
    except ContentLimitError:
        return frozenset()

    if not is_known or any(
        _RESOURCES not in stream for stream in _readers(resources)
    ):
        return frozenset()

    return frozenset(_entries(resources, _XOBJECT)) - drawn


def _readers(resources: Object | None) -> Iterator[Object]:
    """Kendi sözlüğü yoksa bu sözlüğü kullanabilecek içerikler."""
    for item in _entries(resources, _XOBJECT).values():
        if isinstance(item, Stream) and item.get("/Subtype") == "/Form":
            yield item

    for item in _entries(resources, "/Pattern").values():
        if isinstance(item, Stream):
            yield item

    for item in _entries(resources, "/Font").values():
        if isinstance(item, Dictionary) and item.get("/Subtype") == "/Type3":
            yield item

    for item in _entries(resources, "/ExtGState").values():
        mask = item.get("/SMask") if isinstance(item, Dictionary) else None
        group = mask.get("/G") if isinstance(mask, Dictionary) else None

        if isinstance(group, Stream):
            yield group


def _entries(resources: Object | None, category: str) -> dict[str, Object]:
    entries = (
        resources.get(category) if isinstance(resources, Dictionary) else None
    )

    return dict(entries.items()) if isinstance(entries, Dictionary) else {}
