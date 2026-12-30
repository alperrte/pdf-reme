"""Fontun `/ToUnicode` tablosu (ISO 32000-1, 9.10.3)."""

from bisect import bisect_right
from itertools import batched

from pikepdf import Object

from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimitError,
)
from pdf_reme.infrastructure.pdf.content.instructions import (
    Instruction,
    Operand,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.content.stream_decoder import decode_stream
from pdf_reme.infrastructure.pdf.fonts.encodings import readable_text

_END_CHARACTERS = "endbfchar"
_END_RANGES = "endbfrange"
_CODE_SPACE = b"begincodespacerange"
# `beginbfchar` ve `beginbfrange`.
_ENTRIES = b"beginbf"
_INHERITED = b"usecmap"
_TEXT_ENCODING = "utf-16-be"


class UnicodeMap:
    """Kodun sayı değerinden metne. Aralıklar açılmadan saklanır: birkaç
    baytlık bir aralık on binlerce kodu kapsayabilir."""

    def __init__(
        self, characters: dict[int, str], ranges: list[tuple[int, int, str]]
    ) -> None:
        self._characters = characters
        self._ranges = sorted(set(ranges))
        self._starts = [start for start, _, _ in self._ranges]

        if any(
            end >= start
            for (_, end, _), start in zip(
                self._ranges, self._starts[1:], strict=False
            )
        ) or any(
            self._in_range(code) not in (None, text)
            for code, text in characters.items()
        ):
            raise ValueError("Bir kodun birden çok karşılığı var.")

    def text(self, code: int) -> str | None:
        text = self._characters.get(code) or self._in_range(code)

        return None if text is None else readable_text(text)

    def _in_range(self, code: int) -> str | None:
        index = bisect_right(self._starts, code) - 1

        if index < 0:
            return None

        start, end, first = self._ranges[index]

        if code > end:
            return None

        try:
            # Aralıkta ilerleyen, metnin son karakteridir.
            return first[:-1] + chr(ord(first[-1]) + code - start)
        except ValueError:
            return None


def read_unicode_map(stream: Object, budget: ContentBudget) -> UnicodeMap | None:
    """Tamamı okunamayan tablo kullanılmaz: eksik veya kaymış bir eşleme
    yanlış karakter gösterirdi."""
    decoded = decode_stream(stream, budget.limits.font_map_bytes)
    budget.spend("content_bytes", len(decoded.data))

    if decoded.is_damaged:
        return None

    characters: dict[int, str] = {}
    ranges: list[tuple[int, int, str]] = []
    is_valid = True

    def add(instruction: Instruction) -> None:
        nonlocal is_valid
        budget.spend("instructions")

        if instruction.operator not in (_END_CHARACTERS, _END_RANGES):
            return

        operands = instruction.operands

        if operands is None:
            # Kalan font girdisinden çok işlenen var; eksik blok atlanamaz.
            raise ContentLimitError("font_entries")

        budget.spend("font_entries", len(operands) + 1)

        try:
            if instruction.operator == _END_CHARACTERS:
                for code, text in batched(operands, 2, strict=True):
                    _add_character(_code(code), _text(text))
            else:
                for start, end, target in batched(operands, 3, strict=True):
                    _add_range(_code(start), _code(end), target)
        except ValueError:
            is_valid = False

    def _add_character(code: int, text: str) -> None:
        if characters.setdefault(code, text) != text:
            raise ValueError("Bir kodun birden çok karşılığı var.")

    def _add_range(start: int, end: int, target: Operand) -> None:
        if not isinstance(target, tuple):
            ranges.append((start, end, _text(target)))
            return

        budget.spend("font_entries", len(target))

        for code, text in zip(range(start, end + 1), target, strict=False):
            _add_character(code, _text(text))

    is_complete = read_instructions(
        ContentStreams([_without_header(decoded.data)]),
        add,
        budget,
        max_operands=budget.remaining("font_entries") + 1,
    )

    if not is_complete or not is_valid:
        return None

    try:
        return UnicodeMap(characters, ranges)
    except ValueError:
        return None


def _without_header(data: bytes) -> bytes:
    """Eski üreticiler başlıktaki `/CIDSystemInfo` sözlüğünü bozuk yazar;
    eşlemeye etkisi yoktur. Eşleme taşıyan başlık atlanmaz."""
    header, mark, body = data.partition(_CODE_SPACE)

    if not mark or _ENTRIES in header or _INHERITED in header:
        return data

    return body


def _code(value: Operand) -> int:
    if not isinstance(value, bytes) or not value:
        raise ValueError("Karakter kodu değil.")

    return int.from_bytes(value)


def _text(value: Operand) -> str:
    if not isinstance(value, bytes) or not value:
        raise ValueError("Metin değil.")

    # Bütün kodları kendisine eşleyen tablolar vekil aralığını da yazar;
    # yalnızca o kodların metni bilinmez.
    return value.decode(_TEXT_ENCODING, "surrogatepass")
