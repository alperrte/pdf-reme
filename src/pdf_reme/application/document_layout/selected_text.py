"""Seçimin düzenlenecek ve panoya kopyalanacak metni."""

import unicodedata
from dataclasses import dataclass

from pdf_reme.application.document_layout.page_layout import PageLayout
from pdf_reme.domain.document.selection import TextSelection
from pdf_reme.domain.document.text import Glyph

# Metni bilinmeyen harfin yerinde durur: tahmin yazılmaz, eksik de gizlenmez.
UNKNOWN_LETTER = "\ufffd"
# Yazı tipinin birleşik çizdiği harfler (ﬁ, ﬂ…) ayrı ayrı kopyalanır. Öbür
# uyumluluk harfleri, ² gibi, kendileri olarak kalır.
_LIGATURES = {
    code: unicodedata.normalize("NFKC", chr(code))
    for code in range(0xFB00, 0xFB07)
}


@dataclass(frozen=True)
class CopiedText:
    text: str
    # Harflerin hepsinin metni biliniyor mu?
    is_complete: bool

    @property
    def has_letters(self) -> bool:
        return not set(self.text) <= {UNKNOWN_LETTER, " ", "\n"}


def readable_text(layout: PageLayout, selection: TextSelection) -> str:
    """Seçimin metni; belgede çizilmemiş sözcük aralıklarıyla. Bilinmeyen
    harf varsa boştur."""
    if not isinstance(selection.text, str):
        return ""

    return _spaced(layout, selection.glyphs)


def copied_text(layout: PageLayout, selection: TextSelection) -> CopiedText:
    """Seçimin metni, belgedeki satırlarıyla ve okuma sırasında."""
    lines = (
        _spaced(layout, glyphs).strip()
        for glyphs in layout.lines_of(selection)
    )
    text = "\n".join(lines).translate(_LIGATURES)

    return CopiedText(
        unicodedata.normalize("NFC", text), UNKNOWN_LETTER not in text
    )


def _spaced(layout: PageLayout, glyphs: tuple[Glyph, ...]) -> str:
    parts: list[str] = []
    last_word: int | None = None

    for glyph in glyphs:
        text = _letters(glyph)
        word = layout.word_number(glyph)

        if (
            word is not None
            and last_word not in (None, word)
            and not (parts[-1][-1:].isspace() or text[:1].isspace())
        ):
            parts.append(" ")

        parts.append(text)
        last_word = last_word if word is None else word

    return "".join(parts)


def _letters(glyph: Glyph) -> str:
    if not isinstance(glyph.text, str):
        return UNKNOWN_LETTER

    return "".join(
        UNKNOWN_LETTER if unicodedata.category(letter) == "Co" else letter
        for letter in glyph.text
    )
