"""Yeni harflerin fontu ve çizdiği biçimler.

ToUnicode doğru metni söylerken font başka bir harf çizebilir. Eklenen fontun
her harfi, paketli yazı tipinin aynı karakter için çizdiğiyle karşılaştırılır."""

from collections.abc import Sequence
from functools import cache

import uharfbuzz as hb
from pikepdf import Name, Object

from pdf_reme.application.editing.new_text import NewText, TextFormat
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.domain.document.source import ResourceReference
from pdf_reme.domain.document.text import Glyph
from pdf_reme.infrastructure.pdf.editing.page_view import PageView
from pdf_reme.infrastructure.pdf.editing.styled_fonts import (
    font_style,
    restyled,
)
from pdf_reme.infrastructure.pdf.fonts.embedding import FONT_DIRECTORY
from pdf_reme.infrastructure.pdf.fonts.font_style import FontStyle
from pdf_reme.infrastructure.pdf.fonts.outline import outline

_SUBSET_SEPARATOR = "+"
_BOLD = "Bold"


def check_fonts(
    old: PageView,
    new: PageView,
    selected: Sequence[Glyph],
    written: Sequence[Glyph],
    policy: FontPolicy,
    format: TextFormat,
) -> None:
    """`written` harfleri seçimin fontuyla, yalnızca izin varsa paketli bir
    fontla yazılmış olmalıdır. Başka bir yazı tipi istendiyse seçimin fontu
    da olmaz."""
    original = old.font_style(selected[0])

    if original is None:
        raise EditRefusedError(EditRefusalReason.INVALID_OUTPUT)

    style = restyled(original, format)
    kept = _KeptFonts(selected) if style is None else None
    drawings: dict[str | None, _Drawing] = {}

    for glyph in written:
        name = _font_name(glyph)

        if kept is not None and kept.has_written(glyph):
            continue

        if policy is not FontPolicy.ALLOW_SUBSTITUTE:
            raise EditRefusedError(EditRefusalReason.INVALID_OUTPUT)

        if name not in drawings:
            drawings[name] = _Drawing(new.font_object(glyph))

        if not drawings[name].is_right(glyph) or (
            style is not None
            and not drawings[name].is_in_style(
                glyph, style, requires_bold=format.is_bold is True
            )
        ):
            raise EditRefusedError(EditRefusalReason.INVALID_OUTPUT)


def check_added_fonts(
    view: PageView, new: NewText, glyphs: Sequence[Glyph]
) -> None:
    """Eklenen metnin harfleri istenen paketli yazı tipinden mi?"""
    style = font_style(new.family, new.is_bold, new.is_italic)
    drawings: dict[str | None, _Drawing] = {}

    for glyph in glyphs:
        name = _font_name(glyph)

        if name not in drawings:
            drawings[name] = _Drawing(view.font_object(glyph))

        if not drawings[name].is_right(glyph) or not drawings[
            name
        ].is_in_style(glyph, style, requires_bold=new.is_bold):
            raise EditRefusedError(EditRefusalReason.INVALID_OUTPUT)


class _KeptFonts:
    def __init__(self, selected: Sequence[Glyph]) -> None:
        self._main = _font_name(selected[0])
        # Yalnızca seçimde bulunan bir sembolü yazabilen ikinci font.
        self._others = {(_font_name(glyph), glyph.text) for glyph in selected}

    def has_written(self, glyph: Glyph) -> bool:
        name = _font_name(glyph)

        return name == self._main or (name, glyph.text) in self._others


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
        self._bundled = _shapes(path)
        self._name = name

    def is_right(self, glyph: Glyph) -> bool:
        if not isinstance(glyph.text, str) or len(glyph.text) != 1:
            return False

        expected = self._bundled.get_nominal_glyph(ord(glyph.text))

        return bool(expected) and outline(
            self._embedded, int.from_bytes(glyph.code, "big")
        ) == outline(self._bundled, expected)

    def is_in_style(
        self, glyph: Glyph, style: FontStyle, *, requires_bold: bool
    ) -> bool:
        """Harf istenen görünüşteki paketli yazı tipinden mi? Başka dosyadan
        ancak o yazı tipinde bulunmuyorsa gelebilir."""
        wanted = _face_name(style)

        if self._name == wanted:
            return True

        return (_BOLD in self._name or not requires_bold) and not _shapes(
            _bundled_fonts()[wanted]
        ).get_nominal_glyph(ord(glyph.text))


def _face_name(style: FontStyle) -> str:
    family = "Sans"

    if style.is_fixed_pitch:
        family = "Mono"
    elif style.is_serif:
        family = "Serif"

    face = _BOLD * style.is_bold + "Italic" * style.is_italic

    return f"Liberation{family}-{face or 'Regular'}"


@cache
def _shapes(path: str) -> hb.Font:
    return hb.Font(hb.Face(hb.Blob.from_file_path(path)))


@cache
def _bundled_fonts() -> dict[str, str]:
    return {path.stem: str(path) for path in FONT_DIRECTORY.rglob("*.ttf")}


def _font_name(glyph: Glyph) -> str | None:
    font = glyph.style.font

    return font.name if isinstance(font, ResourceReference) else None
