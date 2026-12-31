"""Uygulanan metin değişikliğinin, onu yazan koddan bağımsız denetimi.

Üç soru sorulur: seçilen komutlar dışındaki her bayt ve kaynak aynı mı; kalan
her harf yerinde ve yeni metin seçimin yerinde mi; yeni metin gerçekten
görünüyor, okunuyor ve başka içeriğe değmiyor mu?"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from itertools import takewhile
from math import ceil, isclose
from pathlib import Path

import numpy as np

from pdf_reme.application.editing.new_text import TextFormat
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.domain.document.selection import glyph_key
from pdf_reme.domain.document.source import (
    SourceReference,
)
from pdf_reme.domain.document.text import (
    Glyph,
)
from pdf_reme.infrastructure.pdf.editing.font_check import check_fonts
from pdf_reme.infrastructure.pdf.editing.glyph_check import (
    READ_ERRORS,
    are_same_letters,
    compact,
    has_color,
    is_near,
    is_on_page,
    joined,
)
from pdf_reme.infrastructure.pdf.editing.movement_check import (
    movable_letters,
)
from pdf_reme.infrastructure.pdf.editing.page_comparison import (
    PageDocument,
    is_rest_unchanged,
)
from pdf_reme.infrastructure.pdf.editing.page_view import (
    PageView,
    differs,
    moved_ink,
    user_quads,
)
from pdf_reme.infrastructure.pdf.editing.pixel_area import PixelArea
from pdf_reme.infrastructure.pdf.editing.qt_text import (
    qt_has_text_at,
    qt_text_between,
)
from pdf_reme.infrastructure.pdf.editing.text_collision import (
    EditSide,
    inked,
    text_problem,
)

# Bundan küçük fark kayma değil, hesap yuvarlamasıdır.
_ROUNDOFF = 0.001
# İstenen yazı boyutuna oranla.
_SIZE_TOLERANCE = 1e-3
# Harf çiziminin kutusundan taşabileceği en büyük pay; yüksekliğine oranla.
_OVERHANG = 0.3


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
    policy: FontPolicy,
    format: TextFormat,
    *,
    check_cancelled: Callable[[], None],
) -> None:
    """`before` ve `after`: sayfanın tek sayfalık kopyaları. `selected`:
    `before` sayfasında seçilen harfler. `format`: yeni metnin seçimden
    ayrılması istenen özellikleri. İstenenden başka bir sonuç
    EditRefusedError verir."""
    try:
        with (
            PageView.open(before, check_cancelled) as old,
            PageView.open(after, check_cancelled) as new,
        ):
            chosen = _located(old, selected)
            _check_content(old, new, chosen, format, check_cancelled)
            letters = _check_letters(old, new, chosen, format)

            if joined(letters.written) != text:
                raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)

            _check_format(new, letters.written, format)
            check_fonts(old, new, chosen, letters.written, policy, format)
            _check_view(old, new, chosen, letters)
            _check_reading(before, old, chosen)
            _check_reading(after, new, letters.written)
    except READ_ERRORS as error:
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
    format: TextFormat,
    check_cancelled: Callable[[], None],
) -> None:
    if not is_rest_unchanged(
        PageDocument(old.root, old.page),
        PageDocument(new.root, new.page),
        chosen[0].source.form_path,
        {glyph.source.instruction for glyph in chosen},
        check_cancelled,
        may_change_color=format.color is not None,
    ):
        raise EditRefusedError(EditRefusalReason.UNSELECTED_CONTENT_CHANGED)


def _check_letters(
    old: PageView,
    new: PageView,
    chosen: Sequence[Glyph],
    format: TextFormat,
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
    end = _check_placement(anchor, written, format)
    places, found = user_quads(kept), user_quads(rest)
    moved = _moved(old, replaced, kept, found - places, end - _end(last))
    # Metnin devamı bilerek, yeni metnin bittiği yeri izler.
    places[moved] += end - _end(last)

    if not are_same_letters(kept, rest) or not is_near(places, found):
        raise EditRefusedError(EditRefusalReason.UNSELECTED_TEXT_CHANGED)

    old_commands = {glyph.source for glyph in chosen}

    return _Letters(
        written,
        [(kept[index], rest[index]) for index in moved],
        {glyph.source for glyph in written}
        | {
            after.source
            for before, after in zip(kept, rest, strict=True)
            if before.source in old_commands
        },
    )


def _moved(
    view: PageView,
    replaced: Sequence[Glyph],
    kept: Sequence[Glyph],
    changes: np.ndarray,
    shift: np.ndarray,
) -> list[int]:
    """Aynı komuttaki `replaced` harfleriyle birlikte kaymış harfler.
    Kayanların gerçekten onların devamı olduğuna kaynak sayfadaki
    yerlerinden, yazan koddan ayrı olarak karar verilir."""
    if np.abs(shift).max() <= _ROUNDOFF:
        return []

    last = max(replaced, key=glyph_key)

    following = [
        index
        for index, glyph in enumerate(kept)
        if glyph.source == last.source and glyph_key(glyph) > glyph_key(last)
    ]
    moved = list(
        takewhile(lambda index: _follows(changes[index], shift), following)
    )
    allowed = movable_letters(
        view,
        sorted(replaced, key=glyph_key),
        [kept[index] for index in following],
    )

    if len(moved) not in allowed:
        raise EditRefusedError(EditRefusalReason.UNSELECTED_TEXT_CHANGED)

    return moved


def _check_placement(
    anchor: Glyph, written: Sequence[Glyph], format: TextFormat
) -> np.ndarray:
    """Yeni metnin bittiği yer."""
    end = _start(anchor)
    # Değişmesi istenen özellikleri `_check_format`, fontu `check_fonts`
    # denetler.
    changing = {"font": anchor.style.font}

    if format.size is not None:
        changing["size"] = anchor.style.size

    if format.color is not None:
        changing["fill_color"] = anchor.style.fill_color

    for glyph in written:
        if (
            not is_near(_start(glyph), end)
            or replace(glyph.style, **changing) != anchor.style
            or glyph.reasons - anchor.reasons
        ):
            raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)

        end = _end(glyph)

    return end


def _check_format(
    view: PageView, written: Sequence[Glyph], format: TextFormat
) -> None:
    """Yeni harfler istenen boyutta ve renkte mi?"""
    for glyph in written:
        if format.color is not None and not has_color(glyph, format.color):
            raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)

        if format.size is not None:
            size = view.visible_size(glyph)

            if size is None or not isclose(
                size, format.size, rel_tol=_SIZE_TOLERANCE
            ):
                raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)




def _check_view(
    old: PageView, new: PageView, chosen: Sequence[Glyph], letters: _Letters
) -> None:
    """Komutlar dışında sayfa aynı görünüyor, yeni metin bütünüyle ve
    çakışmadan görünüyor mu?"""
    # Eskiden de görünmeyen devam metni düzenlemeye engel değildir.
    moved = [
        pair
        for pair in letters.moved
        if inked(pair) and is_on_page(old, pair[0])
    ]
    shown = [*inked(letters.written), *(glyph for _, glyph in moved)]

    if not all(is_on_page(new, glyph) for glyph in shown):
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

    if _changes_elsewhere(old, new, replaced, shown):
        raise EditRefusedError(EditRefusalReason.UNSELECTED_TEXT_CHANGED)

    if not replaced or not all(side.shows_all() for side in sides):
        raise EditRefusedError(EditRefusalReason.HIDDEN_RESULT)

    problem = text_problem(*sides)

    if problem is not None:
        raise EditRefusedError(problem)


def _changes_elsewhere(
    old: PageView,
    new: PageView,
    replaced: Sequence[Glyph],
    shown: Sequence[Glyph],
) -> bool:
    """Değişen harflerin çevresi dışında sayfa farklı mı çizildi? Aynı
    komutta yerinde kalan harfleri kendi okuyucumuza güvenmeden denetler."""
    changed = moved_ink(old.full, new.full) | moved_ink(new.full, old.full)
    quads = np.concatenate((old.quads(replaced), new.quads(shown)))

    for quad in quads:
        height = float(np.linalg.norm(quad[3] - quad[0]))
        area = PixelArea.around(quad[None], ceil(_OVERHANG * height))
        changed[
            max(0, area.top) : max(0, area.bottom),
            max(0, area.left) : max(0, area.right),
        ] = False

    return bool(changed.any())


def _check_reading(
    path: Path, view: PageView, glyphs: Sequence[Glyph]
) -> None:
    """Bağımsız okuyucu aynı yerde aynı metni okuyor mu?"""
    visible = inked(glyphs)

    if not visible:
        return

    first, last = view.quads((visible[0], visible[-1]))
    text = joined(glyphs)

    if compact(text) not in compact(
        qt_text_between(path, first, last, view.size)
    ) and not qt_has_text_at(path, text, first, last, view.size):
        raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)





def _start(glyph: Glyph) -> np.ndarray:
    return np.array((glyph.origin.x, glyph.origin.y))


def _end(glyph: Glyph) -> np.ndarray:
    return _start(glyph) + (glyph.advance.x, glyph.advance.y)



def _follows(change: np.ndarray, shift: np.ndarray) -> bool:
    """Değişim, yerinde kalmaktan çok `shift` kadar kaymaya mı yakın?"""
    return (
        is_near(change, shift)
        and np.abs(change - shift).max() < np.abs(change).max()
    )
