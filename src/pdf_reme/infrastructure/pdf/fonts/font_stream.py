"""Fontun akışlarını (CMap, font programı) sınırlı bellekle açar."""

import struct

import pikepdf
from pikepdf import Array, Name, Object

from pdf_reme.infrastructure.pdf.content.budget import ContentBudget
from pdf_reme.infrastructure.pdf.content.stream_decoder import (
    DecodedStream,
    decode_stream,
)
from pdf_reme.infrastructure.pdf.pdf_decode_limits import decoded_size

_MAX_FILTERS = 4


class FontProgramError(Exception):
    """Font programı bozuk veya desteklenmeyen biçimde."""


# Bozuk programda, sonradan okunan bölümler de bunlardan birini verebilir.
PROGRAM_ERRORS = (
    FontProgramError,
    struct.error,
    IndexError,
    KeyError,
    OverflowError,
    ValueError,
    ZeroDivisionError,
)


def open_font_stream(
    stream: Object, limit: int, budget: ContentBudget, counter: str
) -> DecodedStream:
    """`limit` bayttan büyük açılan akış için ContentLimitError verir ve
    açılan her baytı `counter` sınırından düşer."""
    filters = stream.get("/Filter")

    if isinstance(filters, Array) and len(filters) > _MAX_FILTERS:
        return DecodedStream(b"", is_damaged=True)

    decoded = decode_stream(stream, limit)
    # Sonucu bozuk olan akışın katmanları da açılmıştır.
    inner = _inner_bytes(stream, filters, limit) if decoded.raw_size else 0
    budget.spend(counter, max(len(decoded.data), decoded.raw_size) + inner)

    return decoded


def _inner_bytes(stream: Object, filters: object, limit: int) -> int:
    """Süzgeç zincirinin ara katmanları da açılır. Sayılmazlarsa küçük bir
    sonuç veren akış bedelsiz iş yaptırır."""
    if not isinstance(filters, Array) or not all(
        isinstance(name, Name) for name in filters
    ):
        return 0

    names = [Name(str(name)) for name in filters]
    raw = stream.read_raw_bytes()

    with pikepdf.new() as scratch:
        return sum(
            decoded_size(
                scratch.make_stream(raw, Filter=Array(names[:count])), limit
            )
            for count in range(1, len(names))
        )
