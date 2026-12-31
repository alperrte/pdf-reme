"""Numaranın yazı tipi: ortak yazı tipi yığınının Bates'e özgü yüzü."""

from dataclasses import dataclass
from functools import cache

from pdf_reme.application.bates.errors import (
    BatesError,
    BatesErrorReason,
)
from pdf_reme.application.bates.layout import TextMetrics
from pdf_reme.application.bates.options import BatesFont
from pdf_reme.infrastructure.pdf.fonts import embedding
from pdf_reme.infrastructure.pdf.fonts.embedding import (
    FontFile,
    Glyph,
    glyph_texts,
)

__all__ = [
    "FontFile",
    "FontStack",
    "Glyph",
    "ShapedText",
    "glyph_texts",
    "load_fonts",
]

_FAMILIES = {
    BatesFont.SANS: embedding.LIBERATION_SANS,
    BatesFont.SERIF: embedding.LIBERATION_SERIF,
    BatesFont.MONO: embedding.LIBERATION_MONO,
}
# Gömülü fontun adı, alt küme olduğunu altı harfli bir etiketle belirtir.
_SUBSET_TAG = "PDFREM"


@dataclass(frozen=True)
class ShapedText:
    glyphs: tuple[Glyph, ...]
    metrics: TextMetrics
    has_right_to_left: bool


class FontStack(embedding.FontStack):
    def __init__(self, family: BatesFont, bold: bool) -> None:
        super().__init__(_FAMILIES[family], bold, subset_tag=_SUBSET_TAG)

    def shape(self, text: str) -> ShapedText:
        try:
            laid = self.lay_out(text)
        except embedding.MissingCharactersError as error:
            raise BatesError(
                BatesErrorReason.UNSUPPORTED_CHARACTER,
                f"Yazı tipi bu karakterleri içermiyor: {error.characters}",
            ) from error

        return ShapedText(
            laid.glyphs,
            TextMetrics(laid.width, laid.ascent, laid.descent),
            laid.has_right_to_left,
        )


@cache
def load_fonts(family: BatesFont, bold: bool) -> FontStack:
    return FontStack(family, bold)
