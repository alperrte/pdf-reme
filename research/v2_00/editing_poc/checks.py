"""Kayıttan önceki çıktı denetimi: yalnızca istenen değişmiş olmalı.

Üç bağımsız soru sorulur: belgenin kalanı aynı mı, düzenlenen içerikte
seçilen işlemler dışındaki her bayt ve kaynak aynı mı, yeni metin veya
görsel doğru yerde, bütünüyle görünüyor ve başka içeriğe değmiyor mu?"""

import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path

import numpy as np
import pikepdf
from pikepdf import Dictionary, Stream

from pdf_reme.application.compression.cancellation import CancellationToken
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document
from pdf_reme.infrastructure.pdf.structure_check import (
    document_difference,
    page_frame_difference,
)
from pdf_reme.infrastructure.pdf.syntax_check import has_new_syntax_problems

from .collision import (
    HIDDEN,
    PageSide,
    caption_problem,
    image_problem,
    inked,
    text_problem,
)
from .comparison import same_objects, same_outside, stream_settings
from .content import INLINE_IMAGE, ContentSource, Instruction
from .editing import fixed_from
from .engines import display_quads, qt_text_around
from .matrices import Box, Point
from .reader import (
    SHOW_OPERATORS,
    Glyph,
    ImageOccurrence,
    PageContent,
    Scope,
    page_resources,
    read_page,
)
from .visibility import DrawnLayer, drawn_layer, same_drawing, shown_area

_POSITION_TOLERANCE = 0.01
# Görünen alanın dışına taşabilecek pay: harfte yüksekliğin oranı, görselde
# punto.
_GLYPH_OVERFLOW = 0.1
_IMAGE_OVERFLOW = 0.5
_TEXT_OPERATORS = {
    "Tj": frozenset({"TJ", "Tf"}),
    "TJ": frozenset({"TJ", "Tf"}),
    "'": frozenset({"TJ", "Tf", "T*"}),
    '"': frozenset({"TJ", "Tf", "T*", "Tw", "Tc"}),
}
_DRAWING_OPERATORS = frozenset({"Do", INLINE_IMAGE, *SHOW_OPERATORS})
_IMAGE_OPERATORS = frozenset({"q", "cm", "Do", INLINE_IMAGE, "Q"})


# PDFium satır sonundaki tireyi denetim karakteriyle verir. Tireyi kendi
# okuyucumuz ayrıca denetler.
_HYPHENS = dict.fromkeys(map(ord, "-\u00ad\u2010\u2011\x02\ufffe"))


class OutputMismatch(ValueError):
    pass


@dataclass(frozen=True)
class ImageChange:
    edited: ImageOccurrence
    # Görselin yeni yeri; silindiyse boş.
    quad: tuple[Point, ...] = ()
    # Yeni görsel verildiyse, kökündeki `/Image` onu gösteren küçük PDF.
    image: bytes = b""


def check_structure(source: Path, candidate: Path, edited_page: int) -> None:
    """Belge ve düzenlenmeyen sayfalar aynı kalmış mı?"""
    if has_new_syntax_problems(source, candidate, CancellationToken()):
        raise OutputMismatch("sözdizimi")

    with pikepdf.open(source) as old, pikepdf.open(candidate) as new:
        try:
            difference = _document_difference(old, new, edited_page)
        except PDF_OBJECT_ERRORS as error:
            raise OutputMismatch("okunamayan sayfa") from error

    if difference:
        raise OutputMismatch(difference)


def _document_difference(
    old: pikepdf.Pdf, new: pikepdf.Pdf, edited_page: int
) -> str | None:
    difference = document_difference(old, new)

    for page, changed in zip(old.pages, new.pages):
        difference = difference or page_frame_difference(page, changed)

    if difference is None and not same_outside(old, new, edited_page):
        difference = "belgenin kalanı"

    return difference


def check_text_edit(
    source: Path,
    candidate: Path,
    page: int,
    before: PageContent,
    selection: Sequence[Glyph],
    text: str,
) -> None:
    """Yeni metin yerinde, eski metin yok, kalan her harf ve görsel aynı
    yerde mi? QtPdf de seçilen yerde önce eski, sonra yeni metni okumalı."""
    check_structure(source, candidate, page)

    with pikepdf.open(source) as old, pikepdf.open(candidate) as new:
        before, selection = _reopened(old, before, selection)
        show = selection[0].show
        _check_content(
            old,
            new,
            before,
            show.scope,
            {glyph.show.instruction for glyph in selection},
            frozenset().union(
                *(
                    _TEXT_OPERATORS[glyph.show.instruction.operator]
                    for glyph in selection
                )
            ),
        )
        after = read_page(new, page)
        written, moved = _new_glyphs(before, after, selection)

        if "".join(glyph.text or "" for glyph in written) != text:
            raise OutputMismatch("yeni metin")

        _check_placement(selection, written)
        # Eskiden de görünmeyen devam metni düzenlemeye engel değildir.
        moved = [pair for pair in moved if _is_visible(pair[0])]
        shown = [*inked(written), *(new for _, new in moved)]

        if not all(_is_visible(glyph) for glyph in shown):
            raise OutputMismatch("yeni metin görünen alanın dışında")

        old_layer, new_layer = _check_drawing(
            source,
            candidate,
            before,
            after,
            show.scope,
            {glyph.show.instruction for glyph in selection},
            display_quads(old.pages[page], inked(selection)),
            display_quads(new.pages[page], shown),
        )
        replaced = [*inked(selection), *(old for old, _ in moved)]
        problem = text_problem(
            PageSide(old, before, old_layer, replaced),
            PageSide(new, after, new_layer, shown),
        )

        if problem:
            raise OutputMismatch(problem)

        _check_images(before.images, after.images)
        _check_qt_text(source, old.pages[page], page, selection)
        _check_qt_text(candidate, new.pages[page], page, written)


def _reopened(
    pdf: pikepdf.Pdf, before: PageContent, selection: Sequence[Glyph]
) -> tuple[PageContent, list[Glyph]]:
    """Düzenlenen belge kapandı; harflerin fontları açık belgeden okunur."""
    current = read_page(pdf, before.index)
    places = {glyph: at for at, glyph in enumerate(before.glyphs)}

    if len(current.glyphs) != len(before.glyphs):
        raise OutputMismatch("kaynak sayfa")

    return (
        replace(current, changes=before.changes),
        [current.glyphs[places[glyph]] for glyph in selection],
    )


def check_image_edit(
    source: Path,
    candidate: Path,
    page: int,
    before: PageContent,
    change: ImageChange,
) -> None:
    """Sayfada yalnızca istenen görsel mi değişmiş; metin aynı mı?"""
    check_structure(source, candidate, page)
    edited = change.edited

    with pikepdf.open(source) as old, pikepdf.open(candidate) as new:
        _check_content(
            old,
            new,
            before,
            edited.scope,
            {edited.instruction},
            _IMAGE_OPERATORS,
        )
        after = read_page(new, page)
        _check_image(old, new, before, after, change)
        old_quads = display_quads(old.pages[page], [edited])
        written = (
            [after.images[before.images.index(edited)]] if change.quad else []
        )
        new_quads = display_quads(new.pages[page], written)
        old_layer, new_layer = _check_drawing(
            source,
            candidate,
            before,
            after,
            edited.scope,
            {edited.instruction},
            old_quads,
            new_quads,
        )

        sides = (
            PageSide(old, before, old_layer, []),
            PageSide(new, after, new_layer, []),
        )
        problem = caption_problem(*sides, old_quads[0])

        if written and not problem:
            problem = image_problem(
                *sides,
                old_quads[0],
                new_quads[0],
                _shown(source, page, edited, old_layer),
                _shown(candidate, page, written[0], new_layer),
            )

        if problem:
            raise OutputMismatch(problem)

    if len(before.glyphs) != len(after.glyphs) or any(
        not _same_letter(old, new) or not _same_place(old.quad, new.quad)
        for old, new in zip(before.glyphs, after.glyphs)
    ):
        raise OutputMismatch("değişmemesi gereken metin")


def _shown(
    path: Path, page: int, image: ImageOccurrence, layer: DrawnLayer
) -> np.ndarray:
    return shown_area(path, page, image.scope, image.instruction.index, layer)


def _check_image(
    old_pdf: pikepdf.Pdf,
    new_pdf: pikepdf.Pdf,
    before: PageContent,
    after: PageContent,
    change: ImageChange,
) -> None:
    """Öbür görsellerin verisi `_check_content` ile kanıtlanmıştır: hem
    işlemleri hem de adlarının gösterdiği kaynak aynı."""
    index = before.images.index(change.edited)
    expected = [image.quad for image in before.images]
    expected[index : index + 1] = [change.quad] if change.quad else []

    if (
        len(before.scopes) != len(after.scopes)
        or len(expected) != len(after.images)
        or any(
            not _same_place(quad, image.quad)
            for quad, image in zip(expected, after.images)
        )
    ):
        raise OutputMismatch("görsel")

    if not change.quad:
        return

    new = after.images[index]

    if any(
        overflow > max(0, allowed) + _IMAGE_OVERFLOW
        for overflow, allowed in zip(_overflow(new), _overflow(change.edited))
    ):
        raise OutputMismatch("görsel görünen alanın dışında")

    if change.image:
        with pikepdf.open(BytesIO(change.image)) as intended:
            is_same = new.resource is not None and same_objects(
                [(intended.Root.Image, new_pdf.get_object(new.resource))]
            )
    else:
        is_same = change.edited.resource is None or same_objects(
            [
                (
                    old_pdf.get_object(change.edited.resource),
                    new_pdf.get_object(new.resource),
                )
            ]
        )

    if not is_same:
        raise OutputMismatch("görsel")


def _check_drawing(
    source: Path,
    candidate: Path,
    before: PageContent,
    after: PageContent,
    scope: Scope,
    edited: set[Instruction],
    old_quads: np.ndarray,
    new_quads: np.ndarray,
) -> tuple[DrawnLayer, DrawnLayer]:
    """Düzenlenen işlemler dışında sayfa aynı mı görünüyor; eski içeriğin de
    yeninin de her parçası çiziliyor mu?"""
    old_indexes = {item.index for item in edited}
    new_indexes = _written_indexes(before, after, scope)
    old_layer = drawn_layer(source, before.index, scope, old_indexes)
    new_layer = drawn_layer(candidate, before.index, scope, new_indexes)

    if not same_drawing(old_layer, new_layer):
        raise OutputMismatch("seçim dışındaki çizim")

    if not len(old_quads) or not all(
        old_layer.has_ink(quad) for quad in old_quads
    ):
        raise OutputMismatch("eski içerik görünmüyor")

    if not all(new_layer.has_ink(quad) for quad in new_quads):
        raise OutputMismatch(HIDDEN)

    return old_layer, new_layer


def _written_indexes(
    before: PageContent, after: PageContent, scope: Scope
) -> set[int]:
    """Değişen baytların yerine yazılan çizim işlemleri."""
    ranges, shift = [], 0

    for patch in sorted(before.changes[scope], key=lambda item: item.start):
        start = patch.start + shift
        ranges.append((start, start + len(patch.data)))
        shift += len(patch.data) - (patch.end - patch.start)

    return {
        item.index
        for item in after.scopes[scope].instructions
        if item.operator in _DRAWING_OPERATORS
        and any(start <= item.start < end for start, end in ranges)
    }


def _check_content(
    old_pdf: pikepdf.Pdf,
    new_pdf: pikepdf.Pdf,
    before: PageContent,
    scope: Scope,
    edited: set[Instruction],
    operators: frozenset[str],
) -> None:
    """Sayfadan düzenlenen forma kadar: yalnızca `edited` işlemlerinin
    yerine, yalnızca `operators` işleçleri yazılmış; kalan her bayt ve eski
    her kaynak aynı."""
    old, new = old_pdf.pages[before.index], new_pdf.pages[before.index]
    old_resources, new_resources = page_resources(old), page_resources(new)

    for depth in range(len(scope) + 1):
        content = before.scopes[scope[:depth]]
        is_edited = depth == len(scope)
        changed = (
            edited if is_edited else {content.instructions[scope[depth]]}
        )
        patches = before.changes.get(scope[:depth], [])
        written = [
            instruction
            for patch in patches
            for instruction in ContentSource(patch.data, ()).instructions()
        ]

        if (
            {(patch.start, patch.end) for patch in patches}
            != {(item.start, item.end) for item in changed}
            or not {item.operator for item in written}
            <= (operators if is_edited else {"Do"})
            or ContentSource.of(old).data != content.source.data
            or ContentSource.of(new).data != content.source.patched(patches)
            or not _keeps_resources(old_resources, new_resources)
        ):
            raise OutputMismatch("seçim dışındaki içerik")

        if is_edited:
            return

        (call,), (new_call,) = changed, written
        old = old_resources["/XObject"][str(call.operands[0])]
        new = new_resources["/XObject"][str(new_call.operands[0])]

        if not same_objects([(_form_settings(old), _form_settings(new))]):
            raise OutputMismatch("form")

        old_resources = old.get("/Resources", old_resources)
        new_resources = new.get("/Resources", new_resources)


def _form_settings(form: Stream) -> dict[str, object]:
    """Formun içeriği ve kaynakları dışında kalan her şey."""
    settings = stream_settings(form)
    settings.pop("/Resources", None)

    return settings


def _keeps_resources(old: Dictionary, new: Dictionary) -> bool:
    """Eski adların hepsi aynı kaynağı gösteriyor; yeni ad eklenebilir."""
    for category, items in old.items():
        kept = new.get(category)

        if isinstance(items, Dictionary) and isinstance(kept, Dictionary):
            items = dict(items.items())
            kept = {name: kept[name] for name in items if name in kept}

        if not same_objects([(items, kept)]):
            return False

    return True


def _new_glyphs(
    before: PageContent, after: PageContent, selection: Sequence[Glyph]
) -> tuple[list[Glyph], list[tuple[Glyph, Glyph]]]:
    """Yeni harfler; onlarla birlikte kayan harflerin eski ve yeni hâli."""
    chosen = set(selection)
    anchor = selection[0]
    first_fixed = fixed_from(
        [glyph for glyph in selection if glyph.show is anchor.show]
    )
    at = 0
    kept = []
    visible = set(inked(before.glyphs))

    for glyph in before.glyphs:
        if glyph is anchor:
            at = len(kept)
        elif glyph not in chosen:
            kept.append(glyph)

    count = len(after.glyphs) - len(kept)

    if count < 0:
        raise OutputMismatch("harf eksildi")

    rest = [*after.glyphs[:at], *after.glyphs[at + count :]]
    shift: Point | None = None
    moved = []

    for old, new in zip(kept, rest):
        quad = old.quad

        if (
            old.show is anchor.show
            and old.place > anchor.place
            and old.element < first_fixed
        ):
            # Aynı işlemdeki devam metni bilerek, hep birlikte kayar.
            shift = shift or (
                new.origin[0] - old.origin[0],
                new.origin[1] - old.origin[1],
            )
            quad = tuple((x + shift[0], y + shift[1]) for x, y in quad)

            if old in visible:
                moved.append((old, new))

        if not _same_letter(old, new) or not _same_place(quad, new.quad):
            raise OutputMismatch("değişmemesi gereken metin")

    return after.glyphs[at : at + count], moved


def _same_letter(old: Glyph, new: Glyph) -> bool:
    first, second = old.show.state, new.show.state

    return (old.text, old.code, first.font_name, first.size) == (
        new.text,
        new.code,
        second.font_name,
        second.size,
    )


def _check_placement(
    selection: Sequence[Glyph], written: Sequence[Glyph]
) -> None:
    """Yeni harfler seçimin başladığı yerden, aynı boyla ve ardışık."""
    if not written:
        return

    anchor = selection[0]
    starts = [anchor.origin, *(glyph.end for glyph in written)]

    if not _same_place(starts, [glyph.origin for glyph in written]) or any(
        glyph.show.state.size != anchor.show.state.size for glyph in written
    ):
        raise OutputMismatch("yeni metnin yeri")


def _is_visible(glyph: Glyph) -> bool:
    low_left, low_right, high_right, high_left = glyph.quad
    margin = _GLYPH_OVERFLOW * max(
        abs(high_left[0] - low_left[0]), abs(high_left[1] - low_left[1])
    )
    clip = glyph.show.clip
    visible = Box(
        clip.left - margin,
        clip.bottom - margin,
        clip.right + margin,
        clip.top + margin,
    )

    return all(
        visible.contains((low[0] + high[0]) / 2, (low[1] + high[1]) / 2)
        for low, high in ((low_left, high_left), (low_right, high_right))
    )


def _overflow(image: ImageOccurrence) -> tuple[float, float, float, float]:
    box, clip = Box.around(image.quad), image.clip

    return (
        clip.left - box.left,
        clip.bottom - box.bottom,
        box.right - clip.right,
        box.top - clip.top,
    )


def _check_images(
    before: Sequence[ImageOccurrence], after: Sequence[ImageOccurrence]
) -> None:
    if len(before) != len(after) or any(
        old.name != new.name or not _same_place(old.quad, new.quad)
        for old, new in zip(before, after)
    ):
        raise OutputMismatch("görsel")


def _same_place(old, new) -> bool:
    return all(
        abs(first - second) <= _POSITION_TOLERANCE
        for old_point, new_point in zip(old, new)
        for first, second in zip(old_point, new_point)
    )


def _check_qt_text(
    path: Path, page: pikepdf.Page, index: int, glyphs: Sequence[Glyph]
) -> None:
    visible = inked(glyphs)

    if not visible:
        return

    first, last = display_quads(page, (visible[0], visible[-1]))

    with open_document(path) as document:
        read = qt_text_around(document, index, first, last)

    if _compact(glyph.text for glyph in glyphs) not in _compact(read):
        raise OutputMismatch("QtPdf metni aynı yerde okuyamıyor")


def _compact(text: Iterable[str]) -> str:
    joined = unicodedata.normalize("NFKC", "".join(text))

    return "".join(joined.translate(_HYPHENS).split())
