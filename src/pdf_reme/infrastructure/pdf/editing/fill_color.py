"""Dolgu rengini, onu seçmiş komutlarla yeniden kurmak.

Renk değiştirilen metinden sonra eskisi aynen geri konmalıdır; değerlerden
yeniden üretmek renk uzayını kaybettirirdi."""

from collections.abc import Sequence
from dataclasses import dataclass

from pdf_reme.infrastructure.pdf.content.budget import ContentBudget
from pdf_reme.infrastructure.pdf.content.instructions import (
    Instruction,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams

_DEVICE_OPERATORS = frozenset({"g", "rg", "k"})
_DEVICE_SPACES = frozenset({"/DeviceGray", "/DeviceRGB", "/DeviceCMYK"})


@dataclass(frozen=True, slots=True)
class _Fill:
    # İlki renk uzayını, varsa ikincisi içindeki rengi seçer.
    operators: tuple[bytes, ...]
    # Uzay, bu içeriğin kaynaklarındaki bir addır.
    is_named: bool = False


# Sayfanın başlangıç rengi siyahtır.
_INITIAL = _Fill((b"0 g",))


def fill_operators(
    levels: Sequence[tuple[ContentStreams, int]], budget: ContentBudget
) -> tuple[bytes, ...] | None:
    """`levels`: dıştan içe, her içerik ve içinde durulan komutun sırası.
    Renk o komutun yerinde yeniden kurulamıyorsa None."""
    fill: _Fill | None = _INITIAL

    for streams, stop in levels:
        # Dış içeriğin adı formun kaynaklarında başka şeyi gösterebilir.
        if fill is not None and fill.is_named:
            fill = None

        fill = _walk(streams, stop, fill, budget)

    return None if fill is None else fill.operators


def _walk(
    streams: ContentStreams,
    stop: int,
    fill: _Fill | None,
    budget: ContentBudget,
) -> _Fill | None:
    saved: list[_Fill | None] = []

    def follow(instruction: Instruction) -> None:
        nonlocal fill

        if instruction.index >= stop:
            return

        operator = instruction.operator
        raw = streams.data[instruction.start : instruction.end]

        if operator == "q":
            saved.append(fill)
        elif operator == "Q":
            if saved:
                fill = saved.pop()
        elif operator in _DEVICE_OPERATORS:
            fill = _Fill((raw,))
        elif operator == "cs":
            operands = instruction.operands
            is_device = bool(operands) and operands[-1] in _DEVICE_SPACES
            fill = _Fill((raw,), is_named=not is_device)
        elif operator in ("sc", "scn") and fill is not None:
            fill = _Fill((fill.operators[0], raw), fill.is_named)

    read_instructions(streams, follow, budget)

    return fill
