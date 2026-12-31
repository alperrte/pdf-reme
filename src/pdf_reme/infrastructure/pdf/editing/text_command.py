"""Yazı komutunun, seçilmeyen harfleri değişmeden yeniden yazılması."""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from math import inf

from pikepdf import Name

from pdf_reme.domain.document.source import ContentSpan
from pdf_reme.domain.document.text import Glyph, TextStyle
from pdf_reme.infrastructure.pdf.content.budget import ContentBudget
from pdf_reme.infrastructure.pdf.content.instructions import (
    Instruction,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.editing.content_patch import Patch
from pdf_reme.infrastructure.pdf.editing.text_flow import (
    NextLetter,
    continuation,
)
from pdf_reme.infrastructure.pdf.fonts.font_reader import Character

# `TJ` birimi: yazı boyutunun binde biri.
_ADJUSTMENT_UNIT = 1000

_Element = bytes | float


@dataclass(frozen=True, slots=True)
class TextPart:
    """Tek fontla yazılan yeni metin. Genişlik metin uzayındadır."""

    data: bytes
    width: float
    # None: komutun kendi fontu.
    font_name: str | None = None


def advance(style: TextStyle, width: float, *, is_word_space: bool) -> float:
    """Bir harfin metin uzayında kalemi ilerletmesi (ISO 32000-1, 9.4.4)."""
    spacing = style.character_spacing

    if is_word_space:
        spacing += style.word_spacing

    return (width * style.size + spacing) * style.horizontal_scale


@dataclass(frozen=True, slots=True)
class Appearance:
    """Yeni metnin komutunkinden farklı boyutu ve dolgu rengi. Metinden sonra
    eskileri geri kurulur."""

    # None: komutun boyutu.
    size: float | None = None
    # Rengi seçen ve eskisini geri kuran komutlar; renk değişmiyorsa boştur.
    color: bytes = b""
    restore: bytes = b""


_UNCHANGED = Appearance()


class TextCommand:
    """Seçilen harflerin bir bölümünü çizen tek komut."""

    def __init__(
        self,
        glyphs: Sequence[Glyph],
        source: Callable[[ContentSpan], tuple[bytes, ...]],
        budget: ContentBudget,
        following: Sequence[tuple[Glyph, Character]] = (),
    ) -> None:
        """`following`: seçimin komuttaki görünen son harfi, ondan sonra gelen
        harfler ve fonttaki karşılıkları. Verilmezse hiçbiri kaymaz."""
        self.style = glyphs[0].style
        self._span = glyphs[0].source.span
        self._code_length = len(glyphs[0].code)
        self._selected = {(glyph.element, glyph.offset) for glyph in glyphs}
        self._first = min(self._selected)
        self._last = max(self._selected)
        instruction = _read(source(self._span), budget)
        self._operator = instruction.operator
        operand = instruction.operands[-1]
        self._elements: tuple[_Element, ...] = (
            operand if isinstance(operand, tuple) else (operand,)
        )
        # Yeni metinle birlikte kayan son harfin yeri.
        self._flow_end = self._find_flow_end(following)

    def width(self, advances: Iterable[float]) -> float:
        """Seçimin, içindeki harf araları dahil metin uzayındaki eni."""
        kerning = sum(
            element
            for index, element in enumerate(self._elements)
            if isinstance(element, float) and self._is_inside(index)
        )

        return sum(advances) - kerning * self._unit

    def replaced(
        self,
        parts: Sequence[TextPart],
        old_width: float,
        appearance: Appearance = _UNCHANGED,
    ) -> Patch:
        """Seçimin yerine yeni metin. Onun devamı olan harfler yeni metni
        izler; kalem ondan sonra eski yerine döner ve sonrası kaymaz."""
        before, after, fixed = self._remaining()
        change = sum(part.width for part in parts) - old_width

        return self._patch(
            before, parts, [*after, change / self._unit, *fixed], appearance
        )

    def removed(self, old_width: float) -> Patch:
        """Seçim önceki komuttan sürüyor: harfler silinir, kalan her şey
        yerinde durur."""
        before, after, fixed = self._remaining()

        return self._patch(
            before, (), [-old_width / self._unit, *after, *fixed]
        )

    @property
    def has_continuation(self) -> bool:
        """Yeni metnin eni değişince kayacak harf var mı?"""
        return self._flow_end > self._last

    def moves(self, glyph: Glyph) -> bool:
        """Komuttaki harf, seçimin eni değişince kayar mı?"""
        return self._last < (glyph.element, glyph.offset) <= self._flow_end

    @property
    def _unit(self) -> float:
        style = self.style

        return style.size * style.horizontal_scale / _ADJUSTMENT_UNIT

    def _find_flow_end(
        self, following: Sequence[tuple[Glyph, Character]]
    ) -> tuple[int, int]:
        if not following:
            return self._last

        (last, _), *rest = following
        letters: list[NextLetter] = []
        ends: list[tuple[int, int]] = []
        element, gap, space, spaces = last.element, 0.0, 0.0, 0

        for glyph, character in rest:
            gap -= (
                sum(
                    item
                    for item in self._elements[element + 1 : glyph.element]
                    if isinstance(item, float)
                )
                / _ADJUSTMENT_UNIT
            )
            element = glyph.element

            if isinstance(glyph.text, str) and glyph.text.isspace():
                width = advance(
                    glyph.style,
                    character.width,
                    is_word_space=character.is_word_space,
                )
                gap += width / self._unit / _ADJUSTMENT_UNIT
                space = max(space, character.width)
                spaces += 1
            else:
                letters.append(NextLetter(glyph.text, gap, space, spaces))
                ends.append((glyph.element, glyph.offset))
                gap, space, spaces = 0.0, 0.0, 0

        count = continuation(last.text, letters)

        return ends[count - 1] if count else self._last

    def _is_inside(self, index: int) -> bool:
        return self._first[0] < index < self._last[0]

    def _remaining(
        self,
    ) -> tuple[list[_Element], list[_Element], list[_Element]]:
        """Seçimden önce, onunla kayan ve yeri sabit kalan öğeler. Seçimin
        içindeki harf araları seçimle birlikte gider."""
        before: list[_Element] = []
        after: list[_Element] = []
        fixed: list[_Element] = []

        for index, element in enumerate(self._elements):
            if isinstance(element, bytes):
                before.append(self._codes(element, index, end=self._first))
                after.append(
                    self._codes(element, index, self._first, self._flow_end)
                )
                fixed.append(self._codes(element, index, self._flow_end))
            elif index < self._first[0]:
                before.append(element)
            elif index > self._flow_end[0]:
                fixed.append(element)
            elif not self._is_inside(index):
                after.append(element)

        return before, after, fixed

    def _codes(
        self,
        data: bytes,
        index: int,
        start: tuple[int, int] = (-1, 0),
        end: tuple[float, int] = (inf, 0),
    ) -> bytes:
        """`start` harfinden sonra, `end` dahil ona kadar gelen seçilmemiş
        kodlar."""
        size = self._code_length

        return b"".join(
            data[at : at + size]
            for at in range(0, len(data), size)
            if start < (index, at) <= end and (index, at) not in self._selected
        )

    def _patch(
        self,
        before: Sequence[_Element],
        parts: Sequence[TextPart],
        after: Sequence[_Element],
        appearance: Appearance = _UNCHANGED,
    ) -> Patch:
        lines = [*self._line_start()]

        if appearance == _UNCHANGED and all(
            part.font_name is None for part in parts
        ):
            data = [part.data for part in parts]
            lines.append(_array([*before, *data, *after]))
        else:
            lines += [_array(before), appearance.color]
            own = self.style.font.name
            size = appearance.size or self.style.size

            for part in parts:
                name = part.font_name or own
                lines += [font_operator(name, size), _array([part.data])]

            lines += [
                appearance.restore,
                font_operator(own, self.style.size),
                _array(after),
            ]

        # Baştaki ve sondaki boşluk komşu komutlarla yapışmayı önler.
        return Patch(
            self._span, b" %s " % b" ".join(line for line in lines if line)
        )

    def _line_start(self) -> list[bytes]:
        """`'` ve `"` komutlarının yazıdan önceki etkileri (9.4.3)."""
        style = self.style

        if self._operator == "'":
            return [b"T*"]

        if self._operator == '"':
            return [
                b"%s Tw" % number(style.word_spacing),
                b"%s Tc" % number(style.character_spacing),
                b"T*",
            ]

        return []


def font_operator(name: str, size: float) -> bytes:
    return b"%s %s Tf" % (Name(name).unparse(), number(size))


def _read(pieces: Sequence[bytes], budget: ContentBudget) -> Instruction:
    found: list[Instruction] = []
    read_instructions(ContentStreams(pieces), found.append, budget)
    (instruction,) = found

    return instruction


def _array(elements: Iterable[_Element]) -> bytes:
    merged: list[_Element] = []

    for element in elements:
        if not element:
            continue

        if (
            isinstance(element, bytes)
            and merged
            and isinstance(merged[-1], bytes)
        ):
            merged[-1] += element
        else:
            merged.append(element)

    body = b" ".join(
        b"<%s>" % element.hex().encode()
        if isinstance(element, bytes)
        else number(element)
        for element in merged
    )

    return b"[%s] TJ" % body if body else b""


def number(value: float) -> bytes:
    text = f"{value:.8f}".rstrip("0").rstrip(".")

    return (text if text not in ("", "-0") else "0").encode()
