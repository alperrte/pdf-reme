"""Uygulanan metin değişikliğinin, onu yazan koddan bağımsız denetimi.

Üç soru sorulur: seçilen komutlar dışındaki her bayt ve kaynak aynı mı; kalan
her harf yerinde ve yeni metin seçimin yerinde mi; yeni metin gerçekten
görünüyor, okunuyor ve başka içeriğe değmiyor mu?"""

import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.refusal import DocumentRefusedError
from pdf_reme.domain.document.selection import glyph_key
from pdf_reme.domain.document.source import (
    ResourceReference,
    SourceReference,
)
from pdf_reme.domain.document.text import Glyph, TextStyle, Unresolved
from pdf_reme.infrastructure.pdf.content.instructions import Operand
from pdf_reme.infrastructure.pdf.editing.page_comparison import (
    PageDocument,
    edited_operands,
)
from pdf_reme.infrastructure.pdf.editing.page_view import (
    PageView,
    differs,
    user_quads,
)
from pdf_reme.infrastructure.pdf.editing.qt_text import qt_text_between
from pdf_reme.infrastructure.pdf.editing.text_collision import (
    EditSide,
    inked,
    text_problem,
)
from pdf_reme.infrastructure.pdf.editing.text_command import COLUMN_GAP
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS

# Punto.
_POSITION_TOLERANCE = 0.01
# Harfin görünen alanın dışına taşabilecek payı; yüksekliğine oranla.
_OVERFLOW = 0.1
# PDFium satır sonundaki tireyi denetim karakteriyle verir. Tireyi kendi
# okuyucumuz ayrıca denetler.
_HYPHENS = dict.fromkeys(map(ord, "-\u00ad\u2010\u2011\x02\ufffe"))
_READ_ERRORS = (
    *PDF_OBJECT_ERRORS,
    KeyError,
    CompressionError,
    DocumentRefusedError,
)


@dataclass(frozen=True, slots=True)
class _Letters:
    """Yeni sayfanın harfleri: yeni yazılanlar ve onlarla birlikte kayanların
    eski ve yeni hâli."""

    written: list[Glyph]
    moved: list[tuple[Glyph, Glyph]]
    # Değişen komutların yerine yazılanlar; seçilmeyen harfleri de taşır.
    commands: set[SourceReference]


def check_text_edit(
    before: Path,
    after: Path,
    selected: Sequence[Glyph],
    text: str,
    *,
    check_cancelled: Callable[[], None],
) -> None:
    """`before` ve `after`: sayfanın tek sayfalık kopyaları. `selected`:
    `before` sayfasında seçilen harfler. İstenenden başka bir sonuç
    EditRefusedError verir."""
    try:
        with (
            PageView.open(before, check_cancelled) as old,
            PageView.open(after, check_cancelled) as new,
        ):
            chosen = _located(old, selected)
            operands = _check_content(old, new, chosen, check_cancelled)
            letters = _check_letters(old, new, chosen, operands)

            if _joined(letters.written) != text:
                raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)

            _check_view(old, new, chosen, letters)
            _check_reading(before, old, chosen)
            _check_reading(after, new, letters.written)
    except _READ_ERRORS as error:
        raise EditRefusedError(EditRefusalReason.INVALID_OUTPUT) from error


def _located(old: PageView, selected: Sequence[Glyph]) -> list[Glyph]:
    """Seçilen harflerin kopyadaki karşılıkları."""
    wanted = {glyph_key(glyph) for glyph in selected}
    found = {
        key: glyph
        for glyph in old.content.glyphs
        if (key := glyph_key(glyph)) in wanted
    }
    chosen = [found.get(glyph_key(glyph)) for glyph in selected]

    if any(
        copy is None or (copy.code, copy.text) != (glyph.code, glyph.text)
        for copy, glyph in zip(chosen, selected, strict=True)
    ):
        raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)

    return chosen


def _check_content(
    old: PageView,
    new: PageView,
    chosen: Sequence[Glyph],
    check_cancelled: Callable[[], None],
) -> tuple[Operand, ...]:
    """Yeni metnin yazıldığı komutun eski işlenenleri."""
    operands = edited_operands(
        PageDocument(old.root, old.page),
        PageDocument(new.root, new.page),
        chosen[0].source.form_path,
        {glyph.source.instruction for glyph in chosen},
        check_cancelled,
    )

    if operands is None:
        raise EditRefusedError(EditRefusalReason.UNSELECTED_CONTENT_CHANGED)

    return operands[chosen[0].source.instruction]


def _check_letters(
    old: PageView,
    new: PageView,
    chosen: Sequence[Glyph],
    operands: tuple[Operand, ...],
) -> _Letters:
    """Kalan her harf aynı ve yerinde, yeni harfler seçimin başladığı yerden
    ardışık olmalıdır."""
    command = chosen[0].source
    replaced = [glyph for glyph in chosen if glyph.source == command]
    anchor, last = min(replaced, key=glyph_key), max(replaced, key=glyph_key)
    chosen_keys = {glyph_key(glyph) for glyph in chosen}
    kept: list[Glyph] = []
    at = 0

    for glyph in old.content.glyphs:
        if glyph is anchor:
            at = len(kept)

        if glyph_key(glyph) not in chosen_keys:
            kept.append(glyph)

    glyphs = new.content.glyphs
    size = len(glyphs) - len(kept)

    if size < 0:
        raise EditRefusedError(EditRefusalReason.UNSELECTED_TEXT_CHANGED)

    written = list(glyphs[at : at + size])
    rest = [*glyphs[:at], *glyphs[at + size :]]
    end = _check_placement(anchor, written)
    fixed = _first_fixed(operands[-1], last.element)
    is_moved = np.array(
        [
            glyph.source == command
            and glyph_key(glyph) > glyph_key(anchor)
            and glyph.element < fixed
            for glyph in kept
        ],
        dtype=bool,
    )
    places = user_quads(kept)
    # Aynı komuttaki devam metni bilerek, yeni metnin bittiği yeri izler.
    places[is_moved] += end - _end(last)

    if not _are_same_letters(kept, rest) or not _is_near(
        places, user_quads(rest)
    ):
        raise EditRefusedError(EditRefusalReason.UNSELECTED_TEXT_CHANGED)

    old_commands = {glyph.source for glyph in chosen}

    return _Letters(
        written,
        [(kept[index], rest[index]) for index in np.flatnonzero(is_moved)],
        {glyph.source for glyph in written}
        | {
            after.source
            for before, after in zip(kept, rest, strict=True)
            if before.source in old_commands
        },
    )


def _first_fixed(operand: Operand, last_selected: int) -> float:
    """Seçimden sonraki sütun arası; oradan sonrası yerinde kalır."""
    elements = operand if isinstance(operand, tuple) else (operand,)

    return next(
        (
            index
            for index, element in enumerate(elements)
            if index > last_selected
            and isinstance(element, float)
            and abs(element) >= COLUMN_GAP
        ),
        len(elements),
    )


def _check_placement(anchor: Glyph, written: Sequence[Glyph]) -> np.ndarray:
    """Yeni metnin bittiği yer."""
    end = _start(anchor)
    style = _without_font(anchor.style)

    for glyph in written:
        if (
            not _is_near(_start(glyph), end)
            or _without_font(glyph.style) != style
            or glyph.reasons - anchor.reasons
        ):
            raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)

        end = _end(glyph)

    return end


def _are_same_letters(old: Sequence[Glyph], new: Sequence[Glyph]) -> bool:
    """Font, sayfadaki adıyla karşılaştırılır; adın gösterdiği kaynağın aynı
    olduğunu `edited_operands` kanıtlar."""
    same_styles: dict[tuple[int, int], bool] = {}

    for first, second in zip(old, new, strict=True):
        if (first.code, first.text, first.reasons) != (
            second.code,
            second.text,
            second.reasons,
        ):
            return False

        styles = id(first.style), id(second.style)

        if styles not in same_styles:
            same_styles[styles] = _font_name(first.style) == _font_name(
                second.style
            ) and _without_font(first.style) == _without_font(second.style)

        if not same_styles[styles]:
            return False

    return True


def _check_view(
    old: PageView, new: PageView, chosen: Sequence[Glyph], letters: _Letters
) -> None:
    """Komutlar dışında sayfa aynı görünüyor, yeni metin bütünüyle ve
    çakışmadan görünüyor mu?"""
    # Eskiden de görünmeyen devam metni düzenlemeye engel değildir.
    moved = [
        pair
        for pair in letters.moved
        if inked(pair) and _is_on_page(old, pair[0])
    ]
    shown = [*inked(letters.written), *(glyph for _, glyph in moved)]

    if not all(_is_on_page(new, glyph) for glyph in shown):
        raise EditRefusedError(EditRefusalReason.OUTSIDE_VISIBLE_AREA)

    replaced = [*inked(chosen), *(glyph for glyph, _ in moved)]
    sides = (
        EditSide(
            old, old.without({glyph.source for glyph in chosen}), replaced
        ),
        EditSide(new, new.without(letters.commands), shown),
    )

    if old.size != new.size or differs(sides[0].rest, sides[1].rest).any():
        raise EditRefusedError(EditRefusalReason.UNSELECTED_CONTENT_CHANGED)

    if not replaced or not all(side.shows_all() for side in sides):
        raise EditRefusedError(EditRefusalReason.HIDDEN_RESULT)

    problem = text_problem(*sides)

    if problem is not None:
        raise EditRefusedError(problem)


def _check_reading(
    path: Path, view: PageView, glyphs: Sequence[Glyph]
) -> None:
    """Bağımsız okuyucu aynı yerde aynı metni okuyor mu?"""
    visible = inked(glyphs)

    if not visible:
        return

    first, last = view.quads((visible[0], visible[-1]))
    read = qt_text_between(path, first, last, view.size)

    if _compact(_joined(glyphs)) not in _compact(read):
        raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)


def _compact(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).translate(_HYPHENS)

    return "".join(folded.split())


def _joined(glyphs: Iterable[Glyph]) -> str:
    """Bilinmeyen harf hiçbir metne eşit değildir."""
    return "".join(
        glyph.text if isinstance(glyph.text, str) else "\N{REPLACEMENT CHARACTER}"
        for glyph in glyphs
    )


def _is_on_page(view: PageView, glyph: Glyph) -> bool:
    """Harfin iki yan kenarının ortası görünen alanda mı? Kırpma alanını
    çizim denetimi yakalar."""
    ((low_left, low_right, high_right, high_left),) = user_quads([glyph])
    box = view.content.geometry.visible_box
    margin = _OVERFLOW * np.abs(high_left - low_left).max()

    return all(
        box.left - margin <= x <= box.right + margin
        and box.bottom - margin <= y <= box.top + margin
        for x, y in (
            (low_left + high_left) / 2,
            (low_right + high_right) / 2,
        )
    )


def _start(glyph: Glyph) -> np.ndarray:
    return np.array((glyph.origin.x, glyph.origin.y))


def _end(glyph: Glyph) -> np.ndarray:
    return _start(glyph) + (glyph.advance.x, glyph.advance.y)


def _is_near(first: np.ndarray, second: np.ndarray) -> bool:
    return bool((np.abs(first - second) <= _POSITION_TOLERANCE).all())


def _font_name(style: TextStyle) -> object:
    font = style.font

    return font.name if isinstance(font, ResourceReference) else font


def _without_font(style: TextStyle) -> TextStyle:
    return replace(style, font=Unresolved.UNKNOWN)
