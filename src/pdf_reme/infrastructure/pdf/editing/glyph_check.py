"""Sayfa denetimlerinin ortak ölçütleri: harfler aynı mı, yerinde mi, okunan
metin beklenen mi?"""

import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import replace

import numpy as np

from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.domain.document.refusal import DocumentRefusedError
from pdf_reme.domain.document.source import ResourceReference
from pdf_reme.domain.document.text import (
    Color,
    Glyph,
    TextStyle,
    Unresolved,
)
from pdf_reme.infrastructure.pdf.editing.page_view import (
    PageView,
    user_quads,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS

# Çıktı bozuksa okurken doğabilecek hatalar.
READ_ERRORS = (
    *PDF_OBJECT_ERRORS,
    KeyError,
    CompressionError,
    DocumentRefusedError,
)
# Punto.
_POSITION_TOLERANCE = 0.01
_COLOR_TOLERANCE = 1e-6
# Harfin görünen alanın dışına taşabilecek payı; yüksekliğine oranla.
_OVERFLOW = 0.1
# PDFium satır sonundaki tireyi denetim karakteriyle verir. Tireyi kendi
# okuyucumuz ayrıca denetler.
_HYPHENS = dict.fromkeys(map(ord, "-\u00ad\u2010\u2011\x02\ufffe"))


def joined(glyphs: Iterable[Glyph]) -> str:
    """Bilinmeyen harf hiçbir metne eşit değildir."""
    return "".join(
        glyph.text if isinstance(glyph.text, str) else "\N{REPLACEMENT CHARACTER}"
        for glyph in glyphs
    )


def compact(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).translate(_HYPHENS)

    return "".join(folded.split())


def is_near(first: np.ndarray, second: np.ndarray) -> bool:
    return bool((np.abs(first - second) <= _POSITION_TOLERANCE).all())


def has_color(glyph: Glyph, color: Color) -> bool:
    found = glyph.style.fill_color

    return (
        isinstance(found, Color)
        and found.space is color.space
        and np.allclose(
            found.components, color.components, rtol=0, atol=_COLOR_TOLERANCE
        )
    )


def is_on_page(view: PageView, glyph: Glyph) -> bool:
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


def is_whole_on_page(view: PageView, glyph: Glyph) -> bool:
    """Harfin dört köşesi de görünen alanda mı?"""
    (corners,) = user_quads([glyph])
    box = view.content.geometry.visible_box

    return all(
        box.left - _POSITION_TOLERANCE <= x <= box.right + _POSITION_TOLERANCE
        and box.bottom - _POSITION_TOLERANCE
        <= y
        <= box.top + _POSITION_TOLERANCE
        for x, y in corners
    )


def are_same_letters(old: Sequence[Glyph], new: Sequence[Glyph]) -> bool:
    """Font, sayfadaki adıyla karşılaştırılır; adın gösterdiği kaynağın aynı
    olduğunu `is_rest_unchanged` kanıtlar."""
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


def _font_name(style: TextStyle) -> object:
    font = style.font

    return font.name if isinstance(font, ResourceReference) else font


def _without_font(style: TextStyle) -> TextStyle:
    return replace(style, font=Unresolved.UNKNOWN)
