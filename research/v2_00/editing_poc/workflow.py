"""Bir düzenlemenin baştan sona yolu: oku, seç, değiştir, denetle, yayınla."""

import unicodedata
from collections.abc import Callable, Sequence
from io import BytesIO
from pathlib import Path
from typing import TypeVar

import pikepdf

from .checks import ImageChange, check_image_edit, check_text_edit
from .editing import (
    EditRefused,
    TextEdit,
    delete_image,
    replace_image,
    replace_text,
    save_edited,
    transform_image,
)
from .layout import find_text
from .matrices import Matrix, Point, apply, invert
from .reader import Glyph, PageContent, read_page
from .visibility import are_all_visible

MakeImage = Callable[[pikepdf.Pdf], pikepdf.Stream]
Item = TypeVar("Item")


def edit_text(
    source: Path,
    output: Path,
    page: int,
    old: str,
    new: str,
    occurrence: int | None = None,
    *,
    at: Point | None = None,
) -> TextEdit:
    """Geçişi ekrandaki yeri belirler: `at` (punto, sol alttan) ya onun
    üstündedir ya da `occurrence` ekrandaki sırasıdır. İkisi de yoksa metin
    sayfada bir kez geçmelidir; hangisi olduğu tahmin edilmez."""
    # Çıktı da bu biçimle karşılaştırılır.
    new = unicodedata.normalize("NFC", new)
    before: PageContent
    selection: tuple[Glyph, ...]

    def change(pdf: pikepdf.Pdf) -> TextEdit:
        nonlocal before, selection
        before = _read(pdf, page)
        found = find_text(before.glyphs, old, before.to_display)

        if at is not None:
            found = [
                match for match in found if _covers(before, match, *at)
            ]

        if len(found) > 1 and (
            occurrence is None or not are_all_visible(source, before, found)
        ):
            # Görünmeyen geçiş, ekranda sayılan sırayı kaydırır.
            raise EditRefused("ambiguous_selection")

        selection = _pick(found, occurrence or 0)

        return replace_text(pdf, before, selection, new)

    return save_edited(
        source,
        output,
        change,
        lambda candidate: check_text_edit(
            source, candidate, page, before, selection, new
        ),
    )


def edit_image(
    source: Path,
    output: Path,
    page: int,
    occurrence: int,
    *,
    image: MakeImage | None = None,
    move: Matrix | None = None,
) -> None:
    """`image` verilirse değiştirir, `move` verilirse taşır veya ölçekler,
    ikisi de yoksa siler."""
    before: PageContent
    intended: ImageChange

    def change(pdf: pikepdf.Pdf) -> None:
        nonlocal before, intended
        before = _read(pdf, page)
        chosen = _pick(before.images, occurrence)

        if image is not None:
            stream = image(pdf)
            replace_image(pdf, before, chosen, stream)
            intended = ImageChange(chosen, chosen.quad, _alone(stream))
        elif move is not None:
            transform_image(pdf, before, chosen, move)
            moved = tuple(apply(move, *point) for point in chosen.quad)
            intended = ImageChange(chosen, moved)
        else:
            delete_image(pdf, before, chosen)
            intended = ImageChange(chosen)

    save_edited(
        source,
        output,
        change,
        lambda candidate: check_image_edit(
            source, candidate, page, before, intended
        ),
    )


def _alone(image: pikepdf.Stream) -> bytes:
    with pikepdf.new() as pdf:
        pdf.Root.Image = pdf.copy_foreign(image)
        saved = BytesIO()
        pdf.save(saved)

    return saved.getvalue()


def _read(pdf: pikepdf.Pdf, page: int) -> PageContent:
    if not 0 <= page < len(pdf.pages):
        raise EditRefused("page_not_found")

    return read_page(pdf, page)


def _covers(
    content: PageContent, match: Sequence[Glyph], x: float, y: float
) -> bool:
    """Ekrandaki nokta, geçişin harflerinden birinin üstünde mi?"""
    for glyph in match:
        low_left, low_right, _, high_left = (
            apply(content.to_display, *point) for point in glyph.quad
        )
        sides = (
            low_right[0] - low_left[0],
            low_right[1] - low_left[1],
            high_left[0] - low_left[0],
            high_left[1] - low_left[1],
            *low_left,
        )

        try:
            across, up = apply(invert(sides), x, y)
        except ValueError:
            continue

        if 0 <= across <= 1 and 0 <= up <= 1:
            return True

    return False


def _pick(items: Sequence[Item], occurrence: int) -> Item:
    if not 0 <= occurrence < len(items):
        raise EditRefused("empty_selection")

    return items[occurrence]
