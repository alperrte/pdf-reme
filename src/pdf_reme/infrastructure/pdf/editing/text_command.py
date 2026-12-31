"""Yazı komutunun, seçilmeyen harfleri değişmeden yeniden yazılması."""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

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

# Aynı komutta bundan büyük ara, sonraki metnin ayrı bir sütun olduğunu
# gösterir (`TJ` birimi: yazı boyutunun binde biri).
COLUMN_GAP = 1500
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


class TextCommand:
    """Seçilen harflerin bir bölümünü çizen tek komut."""

    def __init__(
        self,
        glyphs: Sequence[Glyph],
        source: Callable[[ContentSpan], tuple[bytes, ...]],
        budget: ContentBudget,
    ) -> None:
        self.style = glyphs[0].style
        self._span = glyphs[0].source.span
        self._code_length = len(glyphs[0].code)
        self._selected = {(glyph.element, glyph.offset) for glyph in glyphs}
        self._first = min(self._selected)
        self._last_element = max(self._selected)[0]
        instruction = _read(source(self._span), budget)
        self._operator = instruction.operator
        operand = instruction.operands[-1]
        self._elements: tuple[_Element, ...] = (
            operand if isinstance(operand, tuple) else (operand,)
        )

    def width(self, advances: Iterable[float]) -> float:
        """Seçimin, içindeki harf araları dahil metin uzayındaki eni."""
        kerning = sum(
            element
            for index, element in enumerate(self._elements)
            if isinstance(element, float) and self._is_inside(index)
        )

        return sum(advances) - kerning * self._unit

    def replaced(self, parts: Sequence[TextPart], old_width: float) -> Patch:
        """Seçimin yerine yeni metin. Aynı sütunda ondan sonra gelen harfler
        yeni metni izler; kalem sütun arasında veya komutun sonunda eski
        yerine döner ve sonrası kaymaz."""
        before, after, fixed = self._remaining()
        change = sum(part.width for part in parts) - old_width

        return self._patch(before, parts, [*after, change / self._unit, *fixed])

    def removed(self, old_width: float) -> Patch:
        """Seçim önceki komuttan sürüyor: harfler silinir, kalan her şey
        yerinde durur."""
        before, after, fixed = self._remaining()

        return self._patch(
            before, (), [-old_width / self._unit, *after, *fixed]
        )

    @property
    def has_following_text(self) -> bool:
        """Yeni metnin eni değişince kayacak harf var mı?"""
        return any(
            isinstance(element, bytes) and element
            for element in self._remaining()[1]
        )

    @property
    def _unit(self) -> float:
        style = self.style

        return style.size * style.horizontal_scale / _ADJUSTMENT_UNIT

    def _is_inside(self, index: int) -> bool:
        return self._first[0] < index < self._last_element

    def _remaining(
        self,
    ) -> tuple[list[_Element], list[_Element], list[_Element]]:
        """Seçimden önce, onunla kayan ve yeri sabit kalan öğeler. Seçimin
        içindeki harf araları seçimle birlikte gider."""
        before: list[_Element] = []
        after: list[_Element] = []
        fixed: list[_Element] = []
        start, offset = self._first
        target = before

        for index, element in enumerate(self._elements):
            if isinstance(element, float):
                if index > self._last_element and abs(element) >= COLUMN_GAP:
                    target = fixed

                if not self._is_inside(index):
                    target.append(element)
            elif index == start:
                before.append(element[:offset])
                after.append(self._unselected(element, index, offset))
                target = after
            else:
                target.append(self._unselected(element, index))

        return before, after, fixed

    def _unselected(self, data: bytes, index: int, start: int = 0) -> bytes:
        size = self._code_length

        return b"".join(
            data[at : at + size]
            for at in range(start, len(data), size)
            if (index, at) not in self._selected
        )

    def _patch(
        self,
        before: Sequence[_Element],
        parts: Sequence[TextPart],
        after: Sequence[_Element],
    ) -> Patch:
        lines = [*self._line_start()]

        if all(part.font_name is None for part in parts):
            data = [part.data for part in parts]
            lines.append(_array([*before, *data, *after]))
        else:
            lines.append(_array(before))

            for part in parts:
                lines += [self._font(part.font_name), _array([part.data])]

            lines += [self._font(self.style.font.name), _array(after)]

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
                b"%s Tw" % _number(style.word_spacing),
                b"%s Tc" % _number(style.character_spacing),
                b"T*",
            ]

        return []

    def _font(self, name: str) -> bytes:
        return b"%s %s Tf" % (Name(name).unparse(), _number(self.style.size))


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
        else _number(element)
        for element in merged
    )

    return b"[%s] TJ" % body if body else b""


def _number(value: float) -> bytes:
    text = f"{value:.8f}".rstrip("0").rstrip(".")

    return (text if text not in ("", "-0") else "0").encode()
