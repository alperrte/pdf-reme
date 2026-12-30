"""Fontun `/ToUnicode` tablosu (ISO 32000-1, 9.10.3)."""

from bisect import bisect_right
from itertools import batched

from pikepdf import Object, Stream

from pdf_reme.domain.document.text import Unresolved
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

_END_CHARACTERS, _END_RANGES = "endbfchar", "endbfrange"
# Bloğu açan ve kapatan komut.
_BLOCKS = {"beginbfchar": _END_CHARACTERS, "beginbfrange": _END_RANGES}
# Bir girdinin işlenen sayısı.
_ENTRY_SIZES = {_END_CHARACTERS: 2, _END_RANGES: 3}
# Başka tabloya dayanan veya kodu metin yerine CID'e bağlayan komutlar.
_UNSUPPORTED = ("usecmap", "begincidchar", "begincidrange")
_END_MAP = "endcmap"
_CODE_SPACE = b"begincodespacerange"
_HEADER_ENTRIES = (
    b"beginbf",
    b"endbf",
    *(name.encode() for name in _UNSUPPORTED),
)
_MAX_CODE_BYTES = 4
# Tek bir kodun karşılığı en çok 512 bayttır (9.10.3).
_MAX_TEXT_BYTES = 512
_TEXT_ENCODING = "utf-16-be"
_UNIT_BYTES = 2
_LAST_UNIT = 0xFFFF
_LOW_BYTE = 0xFF
# Tablonun adını verip karşılığını belirsiz bıraktığı kod.
_UNKNOWN_TEXT = "\ufffd"

_Range = tuple[int, int, bytes]


class UnicodeMap:
    """Karakter kodundan metne. Kodun uzunluğu kimliğinin parçasıdır: `<01>`
    ile `<0001>` ayrı kodlardır. Aralıklar açılmadan saklanır: birkaç baytlık
    bir aralık on binlerce kodu kapsayabilir."""

    def __init__(self, characters: dict[int, str], ranges: list[_Range]) -> None:
        """Kodlar `_key` ile sayıya çevrilmiştir. Bir kodun birden çok
        karşılığı varsa ValueError verir."""
        self._characters = characters
        self._ranges = sorted(set(ranges))
        self._starts = [start for start, _, _ in self._ranges]

        if (
            any(
                end >= start
                for (_, end, _), start in zip(
                    self._ranges, self._starts[1:], strict=False
                )
            )
            or any(
                self._in_range(key) not in (None, text)
                for key, text in characters.items()
            )
            or any(
                len(self._texts(bytes([code]))) > 1
                for code in range(_LOW_BYTE + 1)
            )
        ):
            raise ValueError("Bir kodun birden çok karşılığı var.")

    def text(self, code: bytes) -> str | None:
        """Tablonun yazdığı karşılık; metin olmayan karakter de içerebilir.
        None: tablo bu kodu hiç anmıyor."""
        return next(iter(self._texts(code)), None)

    def _texts(self, code: bytes) -> set[str]:
        keys = [_key(code)]

        if len(code) == 1:
            # Bazı üreticiler tek baytlık fontun kodunu, standarda aykırı
            # olarak, başına sıfır koyup iki bayt yazar.
            keys.append(_key(b"\0" + code))

        return {
            text
            for key in keys
            for text in (self._characters.get(key), self._in_range(key))
            if text is not None
        }

    def _in_range(self, key: int) -> str | None:
        index = bisect_right(self._starts, key) - 1

        if index < 0:
            return None

        start, end, first = self._ranges[index]

        return None if key > end else _text_at(key, start, first)


def _text_at(key: int, start: int, first: bytes) -> str:
    """Aralıkta ilerleyen, metnin son UTF-16 birimidir."""
    first_unit = int.from_bytes(first[-_UNIT_BYTES:])
    unit = first_unit + key - start

    # Metnin son baytı taşarsa sonuç standartta tanımsızdır. Kodun yalnızca
    # son baytı ilerliyorsa görüntüleyiciler yine aynı sonuca varır, öbür
    # durumda ayrışır. Her kodu kendisine eşleyen yaygın tabloda ayrışmaz.
    is_undefined = (
        key > start | _LOW_BYTE
        and unit > first_unit | _LOW_BYTE
        and start != _number(first)
    )

    if is_undefined or unit > _LAST_UNIT:
        return _UNKNOWN_TEXT

    return _decoded(first[:-_UNIT_BYTES] + unit.to_bytes(_UNIT_BYTES))


def read_unicode_map(
    stream: Object, budget: ContentBudget
) -> UnicodeMap | Unresolved:
    """Bozuk tablo için UNKNOWN: eksik veya kaymış bir eşleme yanlış karakter
    gösterirdi. Eksiği bilinen ama okunmayan bir şeye dayanan tablo için
    UNSUPPORTED."""
    if not isinstance(stream, Stream) or "/UseCMap" in stream:
        return Unresolved.UNSUPPORTED

    decoded = decode_stream(stream, budget.limits.font_map_bytes)
    # Aynı akış her font için yeniden açılır; veri vermese de zaman alır.
    budget.spend("content_bytes", max(len(decoded.data), decoded.raw_size))

    if decoded.is_damaged:
        return Unresolved.UNKNOWN

    reader = _MapReader(budget)
    is_complete = read_instructions(
        ContentStreams([_without_header(decoded.data)]),
        reader.handle,
        budget,
        max_operands=budget.remaining("font_entries") + 1,
    )

    return reader.result() if is_complete else Unresolved.UNKNOWN


class _MapReader:
    def __init__(self, budget: ContentBudget) -> None:
        self._budget = budget
        self._characters: dict[int, str] = {}
        self._ranges: list[_Range] = []
        # Açık bloğun kapatan komutu ve bildirdiği girdi sayısı.
        self._block: tuple[str, int] | None = None
        self._is_valid = True
        self._is_supported = True
        # `endcmap` okunmadıysa tablonun sonu eksiktir veya veri tablo değildir.
        self._is_closed = False

    def result(self) -> UnicodeMap | Unresolved:
        is_whole = self._is_closed and self._block is None

        if not (self._is_valid and is_whole):
            return Unresolved.UNKNOWN

        if not self._is_supported:
            return Unresolved.UNSUPPORTED

        try:
            return UnicodeMap(self._characters, self._ranges)
        except ValueError:
            return Unresolved.UNKNOWN

    def handle(self, instruction: Instruction) -> None:
        self._budget.spend("instructions")

        try:
            self._read(instruction)
        except ValueError:
            self._is_valid = False

    def _read(self, instruction: Instruction) -> None:
        operator, operands = instruction.operator, instruction.operands
        block, self._block = self._block, None

        if operator in _ENTRY_SIZES:
            if operands is None:
                # Kalan font girdisinden çok işlenen var.
                raise ContentLimitError("font_entries")

            self._budget.spend("font_entries", len(operands) + 1)
            self._add_block(operator, operands, block)
        elif block is not None:
            raise ValueError("Bloğun içinde yabancı komut var.")
        elif operator in _BLOCKS:
            self._block = (_BLOCKS[operator], _entry_count(operands))
        elif operator in _UNSUPPORTED:
            self._is_supported = False
        elif operator == _END_MAP:
            self._is_closed = True

    def _add_block(
        self,
        operator: str,
        operands: tuple[Operand, ...],
        block: tuple[str, int] | None,
    ) -> None:
        size = _ENTRY_SIZES[operator]
        entries = list(batched(operands, size, strict=True))

        if block != (operator, len(entries)):
            raise ValueError("Bloğun başı veya bildirdiği sayı uymuyor.")

        for entry in entries:
            if operator == _END_CHARACTERS:
                code, target = entry
                self._add_character(_key(code), target)
            else:
                self._add_range(*entry)

    def _add_character(self, key: int, target: Operand) -> None:
        text = _decoded(_target(target))

        if self._characters.setdefault(key, text) != text:
            raise ValueError("Bir kodun birden çok karşılığı var.")

    def _add_range(self, first: Operand, last: Operand, target: Operand) -> None:
        start, end = _key(first), _key(last)

        if end < start or len(first) != len(last):
            raise ValueError("Aralığın uçları uymuyor.")

        if not isinstance(target, tuple):
            self._ranges.append((start, end, _target(target)))
            return

        self._budget.spend("font_entries", len(target))

        for key, item in zip(range(start, end + 1), target, strict=True):
            self._add_character(key, item)


def _without_header(data: bytes) -> bytes:
    """Eski üreticiler başlıktaki `/CIDSystemInfo` sözlüğünü bozuk yazar;
    eşlemeye etkisi yoktur. Eşlemeyi etkileyen başlık atlanmaz."""
    header, mark, body = data.partition(_CODE_SPACE)

    if not mark or any(entry in header for entry in _HEADER_ENTRIES):
        return data

    return body


def _entry_count(operands: tuple[Operand, ...] | None) -> int:
    if operands is None or len(operands) != 1:
        raise ValueError("Bloğun girdi sayısı yok.")

    [count] = operands

    if not isinstance(count, float) or not count.is_integer() or count < 0:
        raise ValueError("Bloğun girdi sayısı geçersiz.")

    return int(count)


def _key(code: Operand) -> int:
    """Kodu, uzunluğunu da taşıyan bir sayıya çevirir; aynı uzunluktaki
    kodların sırası korunur."""
    if not isinstance(code, bytes) or not 0 < len(code) <= _MAX_CODE_BYTES:
        raise ValueError("Karakter kodu değil.")

    return _number(code)


def _number(data: bytes) -> int:
    return int.from_bytes(b"\1" + data)


def _target(value: Operand) -> bytes:
    if (
        not isinstance(value, bytes)
        or not 0 < len(value) <= _MAX_TEXT_BYTES
        or len(value) % _UNIT_BYTES
    ):
        raise ValueError("Metin değil.")

    return value


def _decoded(target: bytes) -> str:
    # Bütün kodları kendisine eşleyen tablolar vekil aralığını da yazar;
    # yalnızca o kodların metni bilinmez.
    return target.decode(_TEXT_ENCODING, "surrogatepass")
