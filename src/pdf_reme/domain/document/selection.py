"""Kullanıcının seçtiği metin."""

from dataclasses import dataclass

from pdf_reme.domain.document.source import PageReference
from pdf_reme.domain.document.text import Glyph, Unresolved
from pdf_reme.domain.document.values import DocumentValueError, require_type


@dataclass(frozen=True, slots=True)
class TextSelection:
    """Harflerin kendisi, okuma sırasında. Aynı metin sayfada başka yerlerde
    de geçebilir; kimlik metin değil, harflerin kaynağıdır."""

    glyphs: tuple[Glyph, ...]

    def __post_init__(self) -> None:
        require_type(self.glyphs, tuple)

        if not self.glyphs:
            raise DocumentValueError("Seçim boş olamaz.")

        for glyph in self.glyphs:
            require_type(glyph, Glyph)

        if len({glyph.source.page for glyph in self.glyphs}) > 1:
            raise DocumentValueError("Seçim tek bir sayfada olmalıdır.")

        if len(set(map(glyph_key, self.glyphs))) != len(self.glyphs):
            raise DocumentValueError("Bir harf iki kez seçilemez.")

    @property
    def page(self) -> PageReference:
        return self.glyphs[0].source.page

    @property
    def text(self) -> str | Unresolved:
        """Harflerin metni; kelimeler arasında çizilmeyen boşluk yoktur. Tek
        harfin metni bile bilinmiyorsa tahmin verilmez."""
        texts = [glyph.text for glyph in self.glyphs]

        if Unresolved.UNKNOWN in texts or Unresolved.UNSUPPORTED in texts:
            return Unresolved.UNKNOWN

        return "".join(texts)


GlyphKey = tuple[tuple[int, ...], int, int, int]


def glyph_key(glyph: Glyph) -> GlyphKey:
    """Harfin sayfadaki tek ve çizim sırasına göre dizilen kimliği."""
    source = glyph.source

    return source.form_path, source.instruction, glyph.element, glyph.offset
