"""Okunan sayfada neyin güvenle yapılabileceği.

Kırpma yolu, saydamlık, yumuşak maske ve karıştırma kipi tek başına engel
değildir: sonucun görünürlüğü çıktı görüntülenerek denetlenir."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Point
from pdf_reme.domain.document.occurrences import ImageOccurrence
from pdf_reme.domain.document.page_content import (
    ContentIssueKind,
    PageContent,
)
from pdf_reme.domain.document.selection import glyph_key
from pdf_reme.domain.document.source import StaleReferenceError
from pdf_reme.domain.document.text import (
    Glyph,
    TextRenderingMode,
    Unresolved,
)
from pdf_reme.domain.text.characters import is_simple

# Aynı harf bu kadar yakında yeniden çizilmişse gölge veya sahte kalındır;
# harf kutusunun yüksekliğine oranla.
_DUPLICATE_SHIFT = 0.15
# Üst üste yığılmış sayfada arama bu kadar karşılaştırmayla sınırlıdır.
_COMPARISONS_PER_GLYPH = 32
_INVISIBLE_MODES = frozenset(
    {TextRenderingMode.INVISIBLE, TextRenderingMode.CLIP}
)


class EditAction(Enum):
    SELECT = "select"
    READ = "read"
    REPLACE_TEXT = "replace_text"
    DELETE_TEXT = "delete_text"
    EDIT_IMAGE = "edit_image"


_CHANGES = frozenset(
    {EditAction.REPLACE_TEXT, EditAction.DELETE_TEXT, EditAction.EDIT_IMAGE}
)
_TEXT_CHANGES = _CHANGES - {EditAction.EDIT_IMAGE}
# Değiştirme dışındaki işlemleri engelleyen harf nedenleri; değiştirmeyi
# hepsi engeller.
_BLOCKING_REASONS = {
    EditAction.SELECT: frozenset(
        {EditabilityReason.HIDDEN_LAYER, EditabilityReason.INVALID_GEOMETRY}
    ),
    EditAction.READ: frozenset(
        {
            EditabilityReason.UNKNOWN_CHARACTER,
            EditabilityReason.CONFLICTING_UNICODE,
        }
    ),
}
# Sayfanın tamamını değiştirmeye kapatan sorunlar. Diğerlerinin etkisi ya
# ilgili harflerin nedenlerindedir ya da yalnızca kendi nesnesindedir.
_PAGE_BLOCKERS = {
    ContentIssueKind.DAMAGED_CONTENT: EditabilityReason.DAMAGED_CONTENT,
    ContentIssueKind.LIMIT_EXCEEDED: (
        EditabilityReason.CONTENT_LIMIT_EXCEEDED
    ),
    ContentIssueKind.CYCLIC_FORM: EditabilityReason.UNSUPPORTED_STRUCTURE,
}


@dataclass(frozen=True, slots=True)
class Decision:
    reasons: frozenset[EditabilityReason]

    @property
    def is_allowed(self) -> bool:
        return not self.reasons


def page_decision(content: PageContent, action: EditAction) -> Decision:
    """Sınırı aşan sayfada hiçbir işlem yapılamaz; diğer sorunlar yalnızca
    değiştirmeyi engeller."""
    return Decision(
        frozenset(
            _PAGE_BLOCKERS[issue.kind]
            for issue in content.issues
            if issue.kind in _PAGE_BLOCKERS
            and (
                action in _CHANGES
                or issue.kind is ContentIssueKind.LIMIT_EXCEEDED
            )
        )
    )


def glyph_decision(glyph: Glyph, action: EditAction) -> Decision:
    reasons = set(glyph.reasons)

    if glyph.text is Unresolved.UNKNOWN:
        reasons.add(EditabilityReason.UNKNOWN_CHARACTER)
    elif glyph.text is Unresolved.UNSUPPORTED:
        reasons.add(EditabilityReason.UNSUPPORTED_FONT)
    elif not _is_simple_text(glyph.text):
        reasons.add(EditabilityReason.COMPLEX_SCRIPT)

    if action in _CHANGES:
        return Decision(frozenset(reasons))

    blocking = _BLOCKING_REASONS[action]

    if action is EditAction.READ and isinstance(glyph.text, Unresolved):
        blocking |= {EditabilityReason.UNSUPPORTED_FONT}

    if (
        action is EditAction.SELECT
        and glyph.style.rendering_mode in _INVISIBLE_MODES
    ):
        blocking |= {EditabilityReason.UNSUPPORTED_TEXT_MODE}

    return Decision(frozenset(reasons & blocking))


def selection_decision(
    content: PageContent, glyphs: Sequence[Glyph], action: EditAction
) -> Decision:
    """Sayfanın engelleri dahildir. Harflerden biri bu içerikte yoksa
    StaleReferenceError verir."""
    reasons = set(page_decision(content, action).reasons)

    if not glyphs:
        return Decision(frozenset(reasons | {EditabilityReason.EMPTY_SELECTION}))

    positions = _positions(content, glyphs)

    for glyph in glyphs:
        reasons |= glyph_decision(glyph, action).reasons

    if action in _TEXT_CHANGES:
        if len({glyph.source.form_path for glyph in glyphs}) > 1:
            reasons.add(EditabilityReason.SEVERAL_FORMS)

        if _is_scattered(content, positions):
            reasons.add(EditabilityReason.SCATTERED_SELECTION)

        if _is_duplicated(content, positions):
            reasons.add(EditabilityReason.DUPLICATED_TEXT)

    return Decision(frozenset(reasons))


def image_decision(content: PageContent, image: ImageOccurrence) -> Decision:
    if image not in content.images:
        raise StaleReferenceError("Görsel sayfanın güncel içeriğine ait değil.")

    reasons = (
        page_decision(content, EditAction.EDIT_IMAGE).reasons | image.reasons
    )

    if image.is_doubtful:
        reasons |= {EditabilityReason.DAMAGED_CONTENT}

    return Decision(reasons)


def _positions(content: PageContent, glyphs: Sequence[Glyph]) -> list[int]:
    """Seçilen harflerin çizim sırasındaki yerleri, artan."""
    wanted = {glyph_key(glyph): glyph for glyph in glyphs}
    positions = []

    for position, candidate in enumerate(content.glyphs):
        glyph = wanted.get(glyph_key(candidate))

        if glyph is not None:
            if glyph != candidate:
                break

            positions.append(position)

    if len(positions) != len(wanted):
        raise StaleReferenceError("Seçim sayfanın güncel içeriğine ait değil.")

    return positions


def _is_scattered(content: PageContent, positions: list[int]) -> bool:
    """Bir komutta seçilenler çizim sırasında bitişik olmalı ve yazı yönünde
    ilerlemelidir; yoksa arada kalan boşluk yeni metinle doldurulamaz."""
    last: dict[tuple, int] = {}

    for position in positions:
        glyph = content.glyphs[position]
        command = glyph.source.form_path, glyph.source.instruction
        previous = last.get(command)
        last[command] = position

        if previous is not None and (
            position != previous + 1
            or _moves_backwards(content.glyphs[previous], glyph)
        ):
            return True

    return False


def _moves_backwards(glyph: Glyph, later: Glyph) -> bool:
    # Kutunun tabanı yazı yönünü, aynalanmış yazıda da, gösterir.
    along_x = glyph.quad.bottom_right.x - glyph.quad.bottom_left.x
    along_y = glyph.quad.bottom_right.y - glyph.quad.bottom_left.y

    if not (along_x or along_y):
        along_x, along_y = glyph.advance.x, glyph.advance.y

    return (later.origin.x - glyph.origin.x) * along_x + (
        later.origin.y - glyph.origin.y
    ) * along_y < 0


def _is_duplicated(content: PageContent, positions: list[int]) -> bool:
    """Seçilen bir harf, seçilmeyen bir harfle aynı yerde de çizilmiş mi?
    Belirlenemeyecek kadar yığılmış sayfa da çoğaltılmış sayılır."""
    selected = [
        glyph
        for glyph in map(content.glyphs.__getitem__, positions)
        if isinstance(glyph.text, str) and not glyph.text.isspace()
    ]

    if not selected:
        return False

    reaches = [_DUPLICATE_SHIFT * _height(glyph) for glyph in selected]
    size = max(max(reaches), 1.0)
    cells: dict[tuple[str, int, int], list[tuple[Point, float]]] = {}

    for glyph, reach in zip(selected, reaches, strict=True):
        column, row = _cell(glyph.origin, size)
        cells.setdefault((glyph.text, column, row), []).append(
            (glyph.origin, reach)
        )

    skipped = set(positions)
    comparisons = _COMPARISONS_PER_GLYPH * len(content.glyphs)

    for position, other in enumerate(content.glyphs):
        if position in skipped or not isinstance(other.text, str):
            continue

        column, row = _cell(other.origin, size)

        for key in (
            (other.text, column + x, row + y)
            for x in (-1, 0, 1)
            for y in (-1, 0, 1)
        ):
            for origin, reach in cells.get(key, ()):
                comparisons -= 1

                if comparisons < 0 or (
                    math.dist(
                        (origin.x, origin.y), (other.origin.x, other.origin.y)
                    )
                    <= reach
                ):
                    return True

    return False


def _height(glyph: Glyph) -> float:
    bottom, top = glyph.quad.bottom_left, glyph.quad.top_left

    return math.hypot(top.x - bottom.x, top.y - bottom.y)


def _cell(point: Point, size: float) -> tuple[int, int]:
    return math.floor(point.x / size), math.floor(point.y / size)


@lru_cache(maxsize=4096)
def _is_simple_text(text: str) -> bool:
    """Harfleri soldan sağa, birleşmeden ve biçim değiştirmeden yazılan bir
    alfabeye ait mi?"""
    return all(map(is_simple, text))
