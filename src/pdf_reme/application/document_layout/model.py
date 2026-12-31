"""Çıkarılmış kelime, satır ve blok. Kutular ekran uzayındadır."""

from dataclasses import dataclass

from pdf_reme.domain.document.geometry import Box
from pdf_reme.domain.document.text import Glyph, Unresolved


@dataclass(frozen=True, slots=True)
class LayoutWord:
    # Taban çizgisi boyunca sırayla.
    glyphs: tuple[Glyph, ...]
    box: Box

    @property
    def text(self) -> str | Unresolved:
        texts = [glyph.text for glyph in self.glyphs]

        if any(isinstance(text, Unresolved) for text in texts):
            return Unresolved.UNKNOWN

        return "".join(texts)


@dataclass(frozen=True, slots=True)
class LayoutLine:
    words: tuple[LayoutWord, ...]
    # Kelimelerin harfleri ve aralarında çizilmiş boşluklar.
    glyphs: tuple[Glyph, ...]
    box: Box

    @property
    def text(self) -> str | Unresolved:
        """Kelimeler, çizilmemiş olsa da tek boşlukla ayrılır."""
        texts = [word.text for word in self.words]

        if Unresolved.UNKNOWN in texts:
            return Unresolved.UNKNOWN

        return " ".join(texts)


@dataclass(frozen=True, slots=True)
class LayoutBlock:
    lines: tuple[LayoutLine, ...]
    box: Box

    @property
    def words(self) -> tuple[LayoutWord, ...]:
        return tuple(word for line in self.lines for word in line.words)

    @property
    def glyphs(self) -> tuple[Glyph, ...]:
        return tuple(glyph for line in self.lines for glyph in line.glyphs)

    @property
    def text(self) -> str | Unresolved:
        texts = [line.text for line in self.lines]

        if Unresolved.UNKNOWN in texts:
            return Unresolved.UNKNOWN

        return "\n".join(texts)
