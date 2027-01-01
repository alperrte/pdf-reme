"""Sayfanın iki halinin bayt ve kaynak düzeyinde karşılaştırılması."""

import re
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass

from pikepdf import Array, Dictionary, Object, Stream

from pdf_reme.domain.document.source import FormPath
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.instructions import (
    Instruction,
    Operand,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.editing.document_comparison import (
    GraphComparison,
)
from pdf_reme.infrastructure.pdf.editing.scope_writer import decoded_stream
from pdf_reme.infrastructure.pdf.editing.unused_objects import unused_objects

_CONTENTS, _RESOURCES = "/Contents", "/Resources"
_FORM_COPY_KEYS = frozenset(
    {_RESOURCES, "/Length", "/Filter", "/DecodeParms", "/DL"}
)
_DRAW = "Do"
_BLANK = re.compile(rb"(?:[\0\t\n\f\r ]|%[^\r\n]*+)*+")
_TEXT_OPERATORS = {
    "Tj": frozenset({"TJ", "Tf"}),
    "TJ": frozenset({"TJ", "Tf"}),
    "'": frozenset({"TJ", "Tf", "T*"}),
    '"': frozenset({"TJ", "Tf", "T*", "Tw", "Tc"}),
}
_FILL_OPERATORS = frozenset({"g", "rg", "k", "cs", "sc", "scn"})


@dataclass(frozen=True, slots=True)
class PageDocument:
    root: Object
    page: Object


@dataclass(frozen=True, slots=True)
class ContentChange:
    edited: tuple[Instruction, ...]
    written: tuple[Instruction, ...]
    # Değişen içeriğin yeni halinde kullanılan kaynaklar.
    resources: Object | None


def is_rest_unchanged(
    old: PageDocument,
    new: PageDocument,
    path: FormPath,
    edited: Collection[int],
    check_cancelled: Callable[[], None],
    *,
    may_change_color: bool = False,
) -> bool:
    """`content_change` gibi; komutların yerine yalnızca yazı komutları, izin
    varsa dolgu rengi komutları da gelebilir."""
    change = content_change(old, new, path, edited, check_cancelled)

    if change is None:
        return False

    allowed: frozenset[str] = frozenset().union(
        *(_TEXT_OPERATORS.get(item.operator, ()) for item in change.edited)
    )

    if may_change_color:
        allowed |= _FILL_OPERATORS

    return {item.operator for item in change.written} <= allowed and all(
        item.operator in _TEXT_OPERATORS for item in change.edited
    )


def content_change(
    old: PageDocument,
    new: PageDocument,
    path: FormPath,
    edited: Collection[int],
    check_cancelled: Callable[[], None],
) -> ContentChange | None:
    """Tek sayfalık iki belgede `path` içeriğindeki `edited` komutlarından
    başka bir şey değişmişse None. Yeni kaynak eklenmiş, artık çizilmeyen
    görsel veya form sözlükten çıkarılmış olabilir; öbürleri aynıdır."""
    comparison = GraphComparison(check_cancelled)
    budgets = [
        ContentBudget(ContentLimits(), check_cancelled) for _ in range(2)
    ]

    if (
        not comparison.pair(old.page, new.page)
        or not comparison.same(old.root, new.root)
        or not comparison.same_entries(
            old.page, new.page, frozenset({_CONTENTS, _RESOURCES})
        )
    ):
        return None

    def keeps_resources() -> bool:
        return comparison.keeps_resources(
            *resources,
            unused_objects(
                resources[0],
                streams[1],
                old.page.get("/Annots"),
                check_cancelled,
            ),
        )

    streams = [page_streams(side.page) for side in (old, new)]
    resources = [side.page.get(_RESOURCES) for side in (old, new)]

    for call in path:
        if not keeps_resources():
            return None

        found = _replaced(*streams, {call}, budgets)

        if found is None:
            return None

        (instruction,), written = found

        if [item.operator for item in (instruction, *written)] != [_DRAW] * 2:
            return None

        forms = [
            drawn_object(source, item.operands)
            for source, item in zip(
                resources, (instruction, *written), strict=True
            )
        ]

        if None in forms or not comparison.same_entries(
            *forms, _FORM_COPY_KEYS
        ):
            return None

        streams = [ContentStreams([decoded_stream(form)]) for form in forms]
        resources = [
            form.get(_RESOURCES, inherited)
            for form, inherited in zip(forms, resources, strict=True)
        ]

    found = _replaced(*streams, edited, budgets)

    if found is None or not keeps_resources():
        return None

    return ContentChange(*map(tuple, found), resources[1])


def _replaced(
    old: ContentStreams,
    new: ContentStreams,
    edited: Collection[int],
    budgets: Sequence[ContentBudget],
) -> tuple[list[Instruction], list[Instruction]] | None:
    """Değişen komutlar ve yerlerine yazılanlar. Aralarındaki her bayt aynı
    kalmamışsa veya yazılanlar okunamıyorsa None."""
    changed: list[Instruction] = []

    def keep(instruction: Instruction) -> None:
        if instruction.index in edited:
            changed.append(instruction)

    read_instructions(old, keep, budgets[0])

    if len(changed) != len(edited) or any(
        item.operands is None for item in changed
    ):
        return None

    written: list[Instruction] = []

    for part in _gaps(old.data, new.data, changed):
        if part is None or not read_instructions(
            ContentStreams([part]), written.append, budgets[1]
        ):
            return None

    if any(item.operands is None for item in written):
        return None

    return changed, written


def _gaps(
    old: bytes, new: bytes, changed: Sequence[Instruction]
) -> Iterator[bytes | None]:
    """Yeni içerikte komutların yerini alan baytlar; eski içeriğin kalanı
    sırasıyla ve eksiksiz bulunamazsa None. Aralarında yalnızca boşluk veya
    yorum olan komutlar tek komut sayılır: boşluk yazılanların içinde de
    geçer, yorum ise görünmez."""
    edges = [0]

    for item in changed:
        if len(edges) > 1 and _BLANK.fullmatch(old, edges[-1], item.start):
            edges.pop()
        else:
            edges.append(item.start)

        edges.append(item.end)

    edges.append(len(old))
    first, *middle, last = (
        old[start:end]
        for start, end in zip(edges[::2], edges[1::2], strict=True)
    )
    end = len(new) - len(last)

    if (
        len(first) > end
        or not new.startswith(first)
        or not new.endswith(last)
    ):
        yield None
        return

    at = len(first)

    for kept in middle:
        found = new.find(kept, at, end)

        if found < 0:
            yield None
            return

        yield new[at:found]
        at = found + len(kept)

    yield new[at:end]


def page_streams(page: Object) -> ContentStreams:
    contents = page.get(_CONTENTS)

    return ContentStreams(
        [
            decoded_stream(item)
            for item in (contents if isinstance(contents, Array) else [contents])
        ]
    )


def drawn_object(
    resources: Object | None, operands: tuple[Operand, ...]
) -> Stream | None:
    objects = (
        resources.get("/XObject") if isinstance(resources, Dictionary) else None
    )

    if not isinstance(objects, Dictionary) or not isinstance(operands[0], str):
        return None

    drawn = objects.get(operands[0])

    return drawn if isinstance(drawn, Stream) else None
