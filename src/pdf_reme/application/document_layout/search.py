"""Satır içinde metin arama."""

import unicodedata

from pdf_reme.application.document_layout.model import LayoutLine
from pdf_reme.domain.document.text import Glyph, Unresolved

# Sorguda bulunamayacak yer tutucu: metni bilinmeyen harf hiçbir şeye uymaz.
_UNKNOWN = "\0"


def normalized(text: str) -> str:
    """Birleşik harfler ("ﬁ") açılır, boşluk dizileri tek boşluk olur."""
    return " ".join(unicodedata.normalize("NFKC", text).split())


def searchable(text: str | Unresolved) -> str:
    if isinstance(text, Unresolved):
        return _UNKNOWN

    return unicodedata.normalize("NFKC", text)


class LineText:
    """Satırın aranabilir metni ve her karakterin geldiği harfler."""

    def __init__(self, line: LayoutLine) -> None:
        characters: list[str] = []
        owners: list[tuple[Glyph, ...]] = []
        # Bir harfin metninin başladığı ve bittiği yerler.
        starts: set[int] = set()
        ends: set[int] = set()
        position = {id(glyph): at for at, glyph in enumerate(line.glyphs)}
        after = 0

        for number, word in enumerate(line.words):
            if number:
                characters.append(" ")
                # Araya çizilmiş boşluklar seçime girer.
                owners.append(
                    line.glyphs[after : position[id(word.glyphs[0])]]
                )

            for glyph in word.glyphs:
                text = searchable(glyph.text)
                starts.add(len(characters))
                characters.extend(text)
                owners.extend([(glyph,)] * len(text))
                ends.add(len(characters))

            after = position[id(word.glyphs[-1])] + 1

        self._text = "".join(characters)
        self._owners = owners
        self._starts = starts
        self._ends = ends

    def matches(self, query: str) -> list[tuple[Glyph, ...]]:
        """Örtüşmeyen geçişler. Birleşik harfin ortasında başlayan veya biten
        geçiş sayılmaz: harfin yarısı seçilemez."""
        found = []
        at = self._text.find(query)

        while at >= 0:
            end = at + len(query)

            if at in self._starts and end in self._ends:
                glyphs = [
                    glyph
                    for owner in self._owners[at:end]
                    for glyph in owner
                ]
                found.append(tuple(_unique(glyphs)))
                at = self._text.find(query, end)
            else:
                at = self._text.find(query, at + 1)

        return found


def _unique(glyphs: list[Glyph]) -> list[Glyph]:
    """Çok karakterli harf bir kez yer alır."""
    return [
        glyph
        for index, glyph in enumerate(glyphs)
        if not index or glyph is not glyphs[index - 1]
    ]
