"""İçeriği komutlara ayırır. Sözcükleri qpdf okur; burada yalnızca komutun
sınırları ve işlenenleri toplanır."""

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from decimal import Decimal

import pikepdf
from pikepdf import Array, Dictionary, Name, Object, String

from pdf_reme.infrastructure.pdf.content.budget import ContentBudget
from pdf_reme.infrastructure.pdf.content.inline_images import is_whole_image
from pdf_reme.infrastructure.pdf.content.marked_content import (
    MarkProperties,
    read_mark_properties,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams

INLINE_IMAGE = "BI"
# Satır içi özellik sözlüğü alabilen işaret.
_MARK_WITH_PROPERTIES = "BDC"
_INLINE_DATA = "ID"
_INLINE_END = "EI"
# PDF'te en çok işlenen alan komut 32 bileşenli renktir (ISO 32000-1, Ek C).
MAX_OPERANDS = 64
# Bölünmüş metni ortaya çıkaran ayırıcı; `ContentStreams` tek satır sonu
# koyar.
_WIDE_SEPARATOR = b"\n\n"

# Sayı, metin (bytes), ad (str) veya bunların dizisi. None, okunamayan ya da
# yorumlayıcının kullanmadığı değerdir.
Operand = float | bytes | str | tuple | None


@dataclass(frozen=True, slots=True)
class Instruction:
    index: int
    operator: str
    # None: sözcüklerden biri okunamadı, sayıları aşırı veya satır içi
    # görselin nerede bittiği belirsiz.
    operands: tuple[Operand, ...] | None
    # Birleşik içerikteki [başlangıç, bitiş) aralığı.
    start: int
    end: int
    # `BDC` işleneni satır içi sözlükse gereken kısmı.
    properties: MarkProperties | None = None


def read_instructions(
    streams: ContentStreams,
    handle: Callable[[Instruction], None],
    budget: ContentBudget,
    max_operands: int = MAX_OPERANDS,
) -> bool:
    """Her komutu okundukça `handle` işlevine verir; içeriğin tamamı bellekte
    listelenmez. `handle` içinden çıkan hata olduğu gibi yükselir. Okunamayan
    sözcük veya yarım komut kaldıysa False döner."""

    def check(instruction: Instruction) -> None:
        if _has_split_string(streams, instruction, budget):
            instruction = Instruction(
                instruction.index,
                instruction.operator,
                None,
                instruction.start,
                instruction.end,
            )

        handle(instruction)

    return _parse(streams.data, check, budget, max_operands)


def _parse(
    data: bytes,
    handle: Callable[[Instruction], None],
    budget: ContentBudget,
    max_operands: int = MAX_OPERANDS,
) -> bool:
    parser = _InstructionParser(handle, budget, max_operands)

    with pikepdf.new() as scratch:
        page = scratch.add_blank_page()
        page.obj.Contents = scratch.make_stream(data)
        page.parse_contents(parser)

        return parser.is_complete and not scratch.get_warnings()


def _has_split_string(
    streams: ContentStreams, instruction: Instruction, budget: ContentBudget
) -> bool:
    """Metin iki akışa bölünmüşse aradaki ayırıcı ona karışmıştır. Bölünme
    PDF'e aykırıdır; hangi karakterlerin yazıldığı görüntüleyiciye kalır."""
    if instruction.operands is None or not streams.crosses_streams(
        instruction.start, instruction.end
    ):
        return False

    again: list[Instruction] = []
    pieces = streams.pieces(streams.span(instruction.start, instruction.end))
    _parse(_WIDE_SEPARATOR.join(pieces), again.append, budget)

    return [item.operands for item in again] != [instruction.operands]


class _InstructionParser(pikepdf.StreamParser):
    def __init__(
        self,
        handle: Callable[[Instruction], None],
        budget: ContentBudget,
        max_operands: int,
    ) -> None:
        super().__init__()
        self._handle = handle
        self._budget = budget
        self._max_operands = max_operands
        self._operands: list[object] = []
        self._start: int | None = None
        self._is_unreadable = False
        self._in_inline_image = False
        self._count = 0
        self.is_complete = True

    def handle_object(self, item: object, offset: int, length: int) -> None:
        self._budget.work()

        if self._start is None:
            self._start = offset

        if not isinstance(item, pikepdf.Operator):
            if len(self._operands) < self._max_operands:
                self._operands.append(item)
            else:
                self._is_unreadable = True

            return

        operator = item.unparse().decode("latin-1")

        if self._in_inline_image:
            self._continue_inline_image(operator, offset + length)
        elif operator == INLINE_IMAGE:
            self.is_complete &= not self._operands
            self._start = offset
            self._in_inline_image = True
        else:
            self._finish(operator, offset + length)

    def handle_eof(self) -> None:
        self.is_complete &= self._start is None

    def _continue_inline_image(self, operator: str, end: int) -> None:
        """`BI … ID … EI` tek komuttur; işleneni yoktur."""
        if operator == _INLINE_END:
            *entries, data = self._operands or (None,)
            self._is_unreadable |= not isinstance(
                data, Object
            ) or not is_whole_image(entries, data.unparse(), self._budget)
            self._in_inline_image = False
            self._operands.clear()
            self._finish(INLINE_IMAGE, end)
        elif operator != _INLINE_DATA:
            self.is_complete = False

    def _finish(self, operator: str, end: int) -> None:
        instruction = Instruction(
            self._count,
            operator,
            None
            if self._is_unreadable
            else tuple(_plain(item, self._budget) for item in self._operands),
            self._start,
            end,
            self._mark_properties(operator),
        )
        self._operands.clear()
        self._start = None
        self._is_unreadable = False
        self._count += 1
        self._handle(instruction)

    def _mark_properties(self, operator: str) -> MarkProperties | None:
        if operator != _MARK_WITH_PROPERTIES or self._is_unreadable:
            return None

        value = self._operands[-1] if self._operands else None

        if not isinstance(value, Dictionary):
            return None

        return read_mark_properties(value)


def _plain(value: object, budget: ContentBudget) -> Operand:
    """pikepdf nesnesi içerik okunduktan sonra yaşamasın diye çevrilir."""
    if isinstance(value, int | Decimal) and not isinstance(value, bool):
        number = float(value)

        return number if math.isfinite(number) else None

    if isinstance(value, String):
        return bytes(value)

    if isinstance(value, Name):
        return _name(value)

    if isinstance(value, Array):
        return tuple(_items(value, budget))

    return None


def _items(array: Array, budget: ContentBudget) -> Iterator[Operand]:
    for item in array:
        budget.work()
        # İç içe dizi alan komut yoktur; derin yuvalama yığını tüketebilir.
        yield None if isinstance(item, Array) else _plain(item, budget)


def _name(value: Name) -> str | None:
    try:
        return str(value)
    except UnicodeDecodeError:
        return None
