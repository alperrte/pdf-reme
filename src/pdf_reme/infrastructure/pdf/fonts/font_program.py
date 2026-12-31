"""Belgeye gömülü font programını açar ve biçimini içeriğinden tanır. PDF'teki
anahtar (`/FontFile…`) biçimi her zaman doğru söylemez."""

from pikepdf import Object, Stream

from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimitError,
)
from pdf_reme.infrastructure.pdf.fonts.cff import CffProgram
from pdf_reme.infrastructure.pdf.fonts.font_stream import (
    PROGRAM_ERRORS,
    open_font_stream,
)
from pdf_reme.infrastructure.pdf.fonts.sfnt import SfntProgram
from pdf_reme.infrastructure.pdf.fonts.type1 import Type1Program

FONT_FILES = ("/FontFile", "/FontFile2", "/FontFile3")
# Type 1 şifresi saf Python ile çözülür; süreyi bu sınırlar.
_MAX_TYPE1_BYTES = 4 * 1024 * 1024
_TYPE1_MARKS = (b"%!", b"\x80\x01")
_CFF_MARK = b"\x01\x00"
_CFF_TABLE = b"CFF "

FontProgram = CffProgram | SfntProgram | Type1Program


def load_program(descriptor: Object, budget: ContentBudget) -> FontProgram | None:
    """Açılamayan, sınırı aşan veya tanınmayan program için None. Sayfa bu
    yüzden okunamaz olmaz; yalnızca programa dayanan bilgi eksik kalır."""
    stream = next(
        (descriptor.get(key) for key in FONT_FILES if key in descriptor), None
    )

    if not isinstance(stream, Stream):
        return None

    limit = budget.remaining("font_program_bytes")

    try:
        decoded = open_font_stream(stream, limit, budget, "font_program_bytes")
    except ContentLimitError:
        return None

    if decoded.is_damaged:
        return None

    try:
        return _parsed(decoded.data)
    except PROGRAM_ERRORS:
        return None


def _parsed(data: bytes) -> FontProgram | None:
    if data.startswith(_TYPE1_MARKS):
        return Type1Program(data) if len(data) <= _MAX_TYPE1_BYTES else None

    if data.startswith(_CFF_MARK):
        return CffProgram(data)

    program = SfntProgram(data)
    outlines = program.table(_CFF_TABLE)

    # OpenType sarmalı CFF'te harf kimliğini içteki program verir.
    return program if outlines is None else CffProgram(outlines)
