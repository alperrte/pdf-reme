"""Belgede metin arama: sayfanın aranabilir metni, sorgu ve eşleşmeler.

Kurallar Türkçe ve İngilizce arayüzde aynıdır. Büyük/küçük harf ayrılmazken
"i", "İ" ve "I" ile; "ı" ise yalnızca "I" ile eşleşir. Böylece "istanbul" hem
"İSTANBUL" hem "ISTANBUL" yazımını bulur, "ı" ile "i" birbirine karışmaz."""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property

from pdf_reme.application.document_layout.model import LayoutBlock
from pdf_reme.domain.document.text import Glyph, Unresolved

# Hiçbir sorguya uymayan iki ayraç: metni bilinmeyen harf ve blok sonu.
_UNKNOWN = "\0"
_BLOCK_END = "\n"
# Satır sonunda sözcüğü böler; başka yerde bazı fontların tire karakteridir.
_SOFT_HYPHEN = "\N{SOFT HYPHEN}"
# Küçültülünce iki karaktere dönüşen "İ" ve "ı" ile "i" arasında belirsiz
# kalan "I" yerine konan, metinde kullanılmayan karakterler.
_DOTTED, _DOTLESS = "\ufdd0", "\ufdd1"
_UPPER_I = str.maketrans({"İ": _DOTTED, "I": _DOTLESS})
_SIGMA = str.maketrans({"ς": "σ"})
_I_FAMILY = {
    "i": f"[i{_DOTTED}{_DOTLESS}]",
    "ı": f"[ı{_DOTLESS}]",
    _DOTTED: f"[i{_DOTTED}]",
    _DOTLESS: f"[iı{_DOTLESS}]",
}
# Aynı işaretin yazı programlarının koyduğu başka biçimleri.
_VARIANTS = str.maketrans(
    {
        **dict.fromkeys("‘’‚‛′´`ʼ", "'"),
        **dict.fromkeys("“”„‟″", '"'),
        **dict.fromkeys("‐‑‒–—―−\u00ad", "-"),
        # Görünmeyen birleştirme ve yön işaretleri.
        **dict.fromkeys("\u200b\u200c\u200d\u200e\u200f\u2060\ufeff", ""),
        _DOTTED: _UNKNOWN,
        _DOTLESS: _UNKNOWN,
    }
)
_COMBINING_DOT = "\N{COMBINING DOT ABOVE}"


@dataclass(frozen=True)
class SearchQuery:
    text: str
    match_case: bool = False
    whole_word: bool = False

    @property
    def is_empty(self) -> bool:
        return not self._cleaned

    def find(self, text: str) -> list[tuple[int, int]]:
        """`PageText.text` içindeki örtüşmeyen geçişlerin sınırları."""
        if self._pattern is None:
            return []

        searched = text if self.match_case else _folded(text)

        return [
            match.span()
            for match in self._pattern.finditer(searched)
            if not self.whole_word or _is_whole(text, *match.span())
        ]

    @cached_property
    def _cleaned(self) -> str:
        return " ".join(_cleaned(self.text).split())

    @cached_property
    def _pattern(self) -> re.Pattern[str] | None:
        query = self._cleaned

        if not query or _UNKNOWN in query:
            return None

        if self.match_case:
            return re.compile(re.escape(query))

        return re.compile(
            "".join(
                _I_FAMILY.get(character) or re.escape(character)
                for character in _folded(query)
            )
        )


class PageText:
    """Okuma sırasındaki metin ve her karakterin geldiği harfler. Sözcükler ve
    bir bloğun satırları tek boşlukla ayrılır; eşleşme blok sınırını aşmaz."""

    def __init__(self, blocks: Iterable[LayoutBlock]) -> None:
        self._characters: list[str] = []
        self._owners: list[tuple[Glyph, ...]] = []

        for block in blocks:
            if self._characters:
                self._append(_BLOCK_END, ())

            self._read(block)

        self.text = "".join(self._characters)
        del self._characters

    def glyphs(self, start: int, end: int) -> tuple[Glyph, ...]:
        """Geçişin harfleri. Birleşik harfin bir bölümü eşleşse de tamamı."""
        found = {
            id(glyph): glyph
            for owners in self._owners[start:end]
            for glyph in owners
        }

        return tuple(found.values())

    def _read(self, block: LayoutBlock) -> None:
        for number, line in enumerate(block.lines):
            if number:
                self._end_line()

            # Kelimeler arasında çizilmiş boşluklar da seçime girer.
            words = {id(word.glyphs[0]) for word in line.words[1:]}
            spaces: list[Glyph] = []
            inked = {id(glyph) for word in line.words for glyph in word.glyphs}

            for glyph in line.glyphs:
                if id(glyph) not in inked:
                    spaces.append(glyph)
                    continue

                if id(glyph) in words:
                    self._append(" ", tuple(spaces))

                spaces.clear()
                self._append_glyph(glyph)

    def _end_line(self) -> None:
        if self._owners[-1:] and _ends_softly(self._owners[-1]):
            self._characters.pop()
            self._owners.pop()
        else:
            self._append(" ", ())

    def _append_glyph(self, glyph: Glyph) -> None:
        text, owners = glyph.text, (glyph,)

        if isinstance(text, Unresolved):
            self._append(_UNKNOWN, owners)
            return

        # Harfin işareti ayrı çizilmişse ikisi tek karakter olur.
        if (
            text
            and unicodedata.combining(text[0])
            and self._characters
            and self._owners[-1]
        ):
            text = self._characters.pop() + text
            owners = self._owners.pop() + owners

        for character in _cleaned(text):
            self._append(character, owners)

    def _append(self, character: str, owners: tuple[Glyph, ...]) -> None:
        # Sorguda da art arda boşluk bulunmaz.
        if character == " " and self._characters[-1:] == [" "]:
            self._owners[-1] += owners
            return

        self._characters.append(character)
        self._owners.append(owners)


def has_unknown(text: str) -> bool:
    return _UNKNOWN in text


def has_letters(text: str) -> bool:
    return any(character.isalnum() for character in text)


def _cleaned(text: str) -> str:
    if text.isascii() and text.isprintable():
        return text.replace("`", "'")

    # NFKC de kimi harfleri bu biçimlere açar (⁻ → −).
    cleaned = unicodedata.normalize(
        "NFKC", text.translate(_VARIANTS)
    ).translate(_VARIANTS)

    return "".join(
        " "
        if character.isspace()
        else _UNKNOWN
        if unicodedata.category(character) in ("Cc", "Co", "Cn")
        else character
        for character in cleaned.replace("i" + _COMBINING_DOT, "i")
    )


def _folded(text: str) -> str:
    """Karakter sayısını değiştirmeden küçük harf."""
    return text.translate(_UPPER_I).lower().translate(_SIGMA)


def _is_whole(text: str, start: int, end: int) -> bool:
    return not (
        (start > 0 and _joins(text[start]) and _joins(text[start - 1]))
        or (
            end < len(text)
            and _joins(text[end - 1])
            and _joins(text[end])
        )
    )


def _joins(character: str) -> bool:
    """Karakter yanındakiyle aynı sözcükte sayılır mı? Bilinmeyen harfin
    sözcüğün devamı olmadığı söylenemez."""
    return (
        character.isalnum()
        or character in ("_", _UNKNOWN)
        or unicodedata.combining(character) > 0
    )


def _ends_softly(owners: Sequence[Glyph]) -> bool:
    text = owners[-1].text if owners else ""

    return isinstance(text, str) and text.endswith(_SOFT_HYPHEN)
