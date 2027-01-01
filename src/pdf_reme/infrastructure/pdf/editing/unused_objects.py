"""Düzenlemeden sonra hiçbir komutun çizmediği görsel ve formlar.

Silinen veya değiştirilen görsel sözlükte kalsaydı verisi çıktıya da yazılırdı.
Kendi `/XObject` sözlüğü olmayan form, desen, Type 3 font ve açıklama görünümü
sayfanınkini kullanabilir; onların çizdiği adlar da kullanılıyor sayılır. Bir
içerik okunamıyorsa hiçbir ad kullanılmıyor sayılmaz."""

from collections.abc import Callable, Iterator

from pikepdf import Array, Dictionary, Object, PdfError, Stream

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
from pdf_reme.infrastructure.pdf.content.stream_decoder import decode_stream

_DRAW = "Do"
_RESOURCES, _XOBJECT = "/Resources", "/XObject"
# Bundan çok içeriği olan sözlükten hiçbir şey çıkarılmaz.
_MAX_READERS = 5_000


class _UnknownUseError(Exception):
    """Çizilen adların tamamı bilinemiyor."""


def unused_objects(
    resources: Object | None,
    streams: ContentStreams,
    annotations: Object | None,
    check_cancelled: Callable[[], None],
) -> frozenset[str]:
    """`resources` sözlüğünün, `streams` içeriğinde ve sözlüğü kullanabilen
    öbür içeriklerde çizilmeyen `/XObject` adları."""
    budget = ContentBudget(ContentLimits(), check_cancelled)

    try:
        drawn = _drawn_names(streams, budget)

        for stream in _borrowers(resources, annotations, check_cancelled):
            decoded = decode_stream(stream, ContentLimits().content_bytes)

            if decoded.is_damaged:
                raise _UnknownUseError

            drawn |= _drawn_names(ContentStreams([decoded.data]), budget)
    except (ContentLimitError, PdfError, _UnknownUseError):
        return frozenset()

    return frozenset(_entries(resources, _XOBJECT)) - drawn


def _drawn_names(streams: ContentStreams, budget: ContentBudget) -> set[object]:
    names: set[object] = set()

    if _DRAW.encode() not in streams.data:
        return names

    def note(instruction: Instruction) -> None:
        if instruction.operator == _DRAW:
            if instruction.operands is None or len(instruction.operands) != 1:
                raise _UnknownUseError

            names.update(instruction.operands)

    if not read_instructions(streams, note, budget):
        raise _UnknownUseError

    return names


def _borrowers(
    resources: Object | None,
    annotations: Object | None,
    check_cancelled: Callable[[], None],
) -> Iterator[Stream]:
    """Sözlükten ve açıklamalardan, iç içe de olsa ulaşılan ve kendi `/XObject`
    sözlüğü olmayan içerikler."""
    pending = [*_readers(resources), *_appearances(annotations)]
    seen: set[tuple[int, int]] = set()

    while pending:
        check_cancelled()
        owner, streams = pending.pop()

        if owner.is_indirect:
            if owner.objgen in seen:
                continue

            seen.add(owner.objgen)

        if len(seen) + len(pending) > _MAX_READERS:
            raise _UnknownUseError

        own = owner.get(_RESOURCES)
        pending += _readers(own)

        if not _entries(own, _XOBJECT):
            yield from streams


_Reader = tuple[Object, list[Stream]]


def _readers(resources: Object | None) -> Iterator[_Reader]:
    """Sözlükteki, içeriği olan kaynaklar ve içerikleri."""
    for item in _entries(resources, _XOBJECT).values():
        if isinstance(item, Stream) and item.get("/Subtype") == "/Form":
            yield item, [item]

    for item in _entries(resources, "/Pattern").values():
        if isinstance(item, Stream):
            yield item, [item]

    for item in _entries(resources, "/Font").values():
        if isinstance(item, Dictionary) and item.get("/Subtype") == "/Type3":
            yield (
                item,
                [
                    glyph
                    for glyph in _entries(item, "/CharProcs").values()
                    if isinstance(glyph, Stream)
                ],
            )

    for item in _entries(resources, "/ExtGState").values():
        mask = item.get("/SMask") if isinstance(item, Dictionary) else None
        group = mask.get("/G") if isinstance(mask, Dictionary) else None

        if isinstance(group, Stream):
            yield group, [group]


def _appearances(annotations: Object | None) -> Iterator[_Reader]:
    """Açıklamaların görünümleri; durumu olanlarda her durum için bir akış."""
    for annotation in (
        annotations if isinstance(annotations, Array) else ()
    ):
        for item in _entries(annotation, "/AP").values():
            for stream in (
                item.values() if isinstance(item, Dictionary) else (item,)
            ):
                if isinstance(stream, Stream):
                    yield stream, [stream]


def _entries(owner: Object | None, key: str) -> dict[str, Object]:
    entries = owner.get(key) if isinstance(owner, Dictionary) else None

    return dict(entries.items()) if isinstance(entries, Dictionary) else {}
