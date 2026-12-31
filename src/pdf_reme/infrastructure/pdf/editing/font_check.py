"""Yeni harflerin fontu ve çizdiği biçimler.

ToUnicode doğru metni söylerken font başka bir harf çizebilir. Eklenen fontun
her harfi, paketli yazı tipinin aynı karakter için çizdiğiyle karşılaştırılır."""

from collections.abc import Sequence
from functools import cache

import uharfbuzz as hb
from pikepdf import Name, Object

from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.domain.document.source import ResourceReference
from pdf_reme.domain.document.text import Glyph
from pdf_reme.infrastructure.pdf.editing.page_view import PageView
from pdf_reme.infrastructure.pdf.fonts.embedding import FONT_DIRECTORY
from pdf_reme.infrastructure.pdf.fonts.outline import outline

_SUBSET_SEPARATOR = "+"


def check_fonts(
    view: PageView,
    selected: Sequence[Glyph],
    written: Sequence[Glyph],
    policy: FontPolicy,
) -> None:
    """`written` harfleri seçimin fontuyla, yalnızca izin varsa paketli bir
    fontla yazılmış olmalıdır."""
    main = _font_name(selected[0])
    # Yalnızca seçimde bulunan bir sembolü yazabilen ikinci font.
    others = {(_font_name(glyph), glyph.text) for glyph in selected}
    drawings: dict[str | None, _Drawing] = {}

    for glyph in written:
        name = _font_name(glyph)

        if name == main or (name, glyph.text) in others:
            continue

        if policy is not FontPolicy.ALLOW_SUBSTITUTE:
            raise EditRefusedError(EditRefusalReason.INVALID_OUTPUT)

        if name not in drawings:
            drawings[name] = _Drawing(view.font_object(glyph))

        if not drawings[name].is_right(glyph):
            raise EditRefusedError(EditRefusalReason.INVALID_OUTPUT)


class _Drawing:
    """Eklenen fontun ve aynı adlı paketli yazı tipinin çizimleri."""

    def __init__(self, font: Object | None) -> None:
        if font is None or font.Encoding != Name("/Identity-H"):
            raise EditRefusedError(EditRefusalReason.INVALID_OUTPUT)

        (descendant,) = font.DescendantFonts
        name = str(font.BaseFont).partition(_SUBSET_SEPARATOR)[2]
        path = _bundled_fonts().get(name)

        # Kod, harf numarasının kendisi olmalıdır.
        if path is None or descendant.CIDToGIDMap != Name.Identity:
            raise EditRefusedError(EditRefusalReason.INVALID_OUTPUT)

        program = descendant.FontDescriptor.FontFile2.read_bytes()
        self._embedded = hb.Font(hb.Face(program))
        self._bundled = hb.Font(hb.Face(hb.Blob.from_file_path(path)))

    def is_right(self, glyph: Glyph) -> bool:
        if not isinstance(glyph.text, str) or len(glyph.text) != 1:
            return False

        expected = self._bundled.get_nominal_glyph(ord(glyph.text))

        return bool(expected) and outline(
            self._embedded, int.from_bytes(glyph.code, "big")
        ) == outline(self._bundled, expected)


@cache
def _bundled_fonts() -> dict[str, str]:
    return {path.stem: str(path) for path in FONT_DIRECTORY.rglob("*.ttf")}


def _font_name(glyph: Glyph) -> str | None:
    font = glyph.style.font

    return font.name if isinstance(font, ResourceReference) else None
