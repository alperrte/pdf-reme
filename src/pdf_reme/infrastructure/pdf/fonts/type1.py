"""Type 1 font programı: yerleşik kodlama, harf adları ve genişlikler (Adobe
Type 1 Font Format). Kodlama açık başlıktadır; harf programları yalnızca
genişlik veya çizim sorulunca şifreden çözülür."""

import re
from functools import cached_property

from pdf_reme.infrastructure.pdf.fonts.cff import STANDARD_NAMES
from pdf_reme.infrastructure.pdf.fonts.font_stream import (
    PROGRAM_ERRORS,
    FontProgramError,
)

_PFB_MARK = 0x80
_PFB_HEADER_BYTES = 6
_PFB_END = 3
_EEXEC = b"eexec"
_EEXEC_KEY, _CHARSTRING_KEY = 55665, 4330
_KEY_MULTIPLIER, _KEY_INCREMENT = 52845, 22719
_EEXEC_SKIP = 4
_DEFAULT_LEN_IV = 4
_DEFAULT_SCALE = 0.001
_MAX_GLYPHS = 65_535
_MAX_STEPS = 10_000
_MAX_CALLS = 10
_MAX_STACK = 48
_NAME = rb"[^\s/\[\]{}()<>%]{1,127}"
_COMMENT = re.compile(rb"%[^\r\n]*")
_STANDARD_DEFINITION = re.compile(rb"/Encoding\s+StandardEncoding\s+def")
_ENCODING_ENTRY = re.compile(rb"dup\s+(\d{1,5})\s*/(" + _NAME + rb")\s+put")
_FONT_MATRIX = re.compile(rb"/FontMatrix\s*\[\s*([-+.\deE]{1,32})")
_LEN_IV = re.compile(rb"/lenIV\s+(-?\d{1,3})\s+def")
_CHAR_STRING = re.compile(rb"/(" + _NAME + rb")\s+(\d{1,6})\s+(?:RD|-\|) ")
_SUBROUTINE = re.compile(rb"dup\s+(\d{1,5})\s+(\d{1,6})\s+(?:RD|-\|) ")
_HEX_SECTION = re.compile(rb"[0-9A-Fa-f\s]*")

# Type 1 işleçleri; iki baytlıklar 1200 eklenerek yazılır.
_CALLSUBR, _RETURN, _ESCAPE, _HSBW, _ENDCHAR = 10, 11, 12, 13, 14
_SEAC, _SBW, _DIV, _OTHER_SUBR, _POP = 1206, 1207, 1212, 1216, 1217
_DRAWING = frozenset({5, 6, 7, 8, 30, 31, _SEAC})
# hstem, vstem, closepath, moveto'lar, dotsection, stem3'ler, setcurrentpoint.
_IGNORED = frozenset({1, 3, 4, 9, 21, 22, 1200, 1201, 1202, 1233})
# Esnek eğri yordamları; 3 yalnızca ipucu değiştirir.
_FLEX_SUBRS = frozenset({0, 1, 2})


class Type1Program:
    """Harf kimliği, harfin programdaki sırasıdır."""

    def __init__(self, data: bytes) -> None:
        clear, _, self._encrypted = _without_segments(data).partition(_EEXEC)
        clear = _COMMENT.sub(b"", clear)
        self.encoding = _encoding(clear)
        matrix = _FONT_MATRIX.search(clear)
        self._scale = float(matrix[1]) if matrix else _DEFAULT_SCALE
        self._runs: dict[int, tuple[float | None, bool]] = {}

    @property
    def glyph_count(self) -> int:
        return len(self._glyphs[0])

    def glyph_name(self, gid: int) -> str | None:
        names = self._glyphs[0]

        return names[gid] if 0 <= gid < len(names) else None

    def glyph_by_name(self, name: str) -> int | None:
        return self._glyphs_by_name.get(name)

    def advance(self, gid: int) -> float | None:
        width = self._run(gid)[0]

        return None if width is None else width * self._scale

    def is_blank(self, gid: int) -> bool:
        return not self._run(gid)[1]

    def drawing(self, gid: int) -> object:
        """Aynı görünen harflerde eşit olan değer."""
        _, programs, _, skip = self._glyphs

        return _charstring(programs[gid], skip)

    @cached_property
    def _glyphs_by_name(self) -> dict[str, int]:
        return {name: gid for gid, name in enumerate(self._glyphs[0])}

    @cached_property
    def _glyphs(self) -> tuple[list[str], list[bytes], dict[int, bytes], int]:
        """Harf adları, programları, alt programlar ve atılacak bayt sayısı."""
        private = _decrypted(_binary(self._encrypted), _EEXEC_KEY)[_EEXEC_SKIP:]
        start = private.find(b"/CharStrings")
        skip = _LEN_IV.search(private)
        names: list[str] = []
        programs: list[bytes] = []

        if start < 0:
            return names, programs, {}, 0

        for match, program in _binary_entries(private, _CHAR_STRING, start):
            names.append(match[1].decode("latin-1"))
            programs.append(program)

        subroutines = {
            int(match[1]): program
            for match, program in _binary_entries(private[:start], _SUBROUTINE, 0)
        }
        length = int(skip[1]) if skip else _DEFAULT_LEN_IV

        return names, programs, subroutines, length

    def _run(self, gid: int) -> tuple[float | None, bool]:
        if gid not in self._runs:
            try:
                self._runs[gid] = self._interpret(gid)
            except PROGRAM_ERRORS:
                self._runs[gid] = None, False

        return self._runs[gid]

    def _interpret(self, gid: int) -> tuple[float | None, bool]:
        _, programs, subroutines, skip = self._glyphs

        if not 0 <= gid < len(programs):
            return None, False

        frames = [(_charstring(programs[gid], skip), 0)]
        stack: list[float] = []
        results: list[float] = []
        width = None

        for _ in range(_MAX_STEPS):
            program, position = frames.pop()
            operator = program[position]

            if operator >= 32:
                value, position = _number(program, position)
                stack.append(value)
                frames.append((program, position))

                if len(stack) > _MAX_STACK:
                    raise FontProgramError("Yığın taştı.")

                continue

            position += 1

            if operator == _ESCAPE:
                operator = 1200 + program[position]
                position += 1

            if operator == _RETURN:
                continue

            frames.append((program, position))

            if operator == _ENDCHAR:
                return width, False

            if operator in _DRAWING:
                return width, True

            if operator in (_HSBW, _SBW):
                width = stack[1 if operator == _HSBW else 2]
                stack.clear()
            elif operator == _CALLSUBR:
                subroutine = subroutines.get(int(stack.pop()))

                if subroutine is None or len(frames) >= _MAX_CALLS:
                    raise FontProgramError("Alt program çağrılamıyor.")

                frames.append((_charstring(subroutine, skip), 0))
            elif operator == _DIV:
                divisor = stack.pop()
                stack.append(stack.pop() / divisor)
            elif operator == _OTHER_SUBR:
                index, count = int(stack.pop()), int(stack.pop())

                if index in _FLEX_SUBRS:
                    return width, True

                if not 0 <= count <= len(stack):
                    raise FontProgramError("Yordam işleneni eksik.")

                results = stack[len(stack) - count :]
                del stack[len(stack) - count :]
            elif operator == _POP:
                stack.append(results.pop())
            elif operator in _IGNORED:
                stack.clear()
            else:
                raise FontProgramError("Bilinmeyen harf işleci.")

        raise FontProgramError("Harf programı bitmiyor.")


def _without_segments(data: bytes) -> bytes:
    """PFB biçimi veriyi uzunluğu yazılı parçalara böler."""
    if not data or data[0] != _PFB_MARK:
        return data

    parts = []
    position = 0

    while position + _PFB_HEADER_BYTES <= len(data) and data[position] == _PFB_MARK:
        if data[position + 1] == _PFB_END:
            break

        length = int.from_bytes(data[position + 2 : position + 6], "little")
        start = position + _PFB_HEADER_BYTES
        parts.append(data[start : start + length])
        position = start + length

    return b"".join(parts)


def _encoding(clear: bytes) -> dict[int, str]:
    if _STANDARD_DEFINITION.search(clear):
        return STANDARD_NAMES

    start = clear.find(b"/Encoding")

    if start < 0:
        return {}

    return {
        int(match[1]): match[2].decode("latin-1")
        for match in _ENCODING_ENTRY.finditer(clear, start)
        if int(match[1]) <= 0xFF and match[2] != b".notdef"
    }


def _binary(data: bytes) -> bytes:
    """eexec bölümü ikili veya onaltılık yazılır."""
    data = data.lstrip(b" \t\r\n")
    head = data[:_EEXEC_SKIP]

    if not head or head.strip(b"0123456789abcdefABCDEF"):
        return data

    digits = b"".join(_HEX_SECTION.match(data)[0].split())

    return bytes.fromhex(digits[: len(digits) // 2 * 2].decode("ascii"))


def _decrypted(data: bytes, key: int) -> bytes:
    result = bytearray(len(data))

    for index, byte in enumerate(data):
        result[index] = byte ^ (key >> 8)
        key = ((byte + key) * _KEY_MULTIPLIER + _KEY_INCREMENT) & 0xFFFF

    return bytes(result)


def _charstring(program: bytes, skip: int) -> bytes:
    """`lenIV` -1 ise harf programı şifresizdir."""
    if skip < 0:
        return program

    return _decrypted(program, _CHARSTRING_KEY)[skip:]


def _binary_entries(data: bytes, pattern: re.Pattern, start: int):
    """`ad uzunluk RD <ikili>` girdileri. Arama ikili verinin içine girmez."""
    for _ in range(_MAX_GLYPHS):
        match = pattern.search(data, start)

        if match is None:
            return

        start = match.end() + int(match[2])
        yield match, data[match.end() : start]


def _number(data: bytes, position: int) -> tuple[float, int]:
    first = data[position]

    if first <= 246:
        return first - 139, position + 1

    if first <= 250:
        return (first - 247) * 256 + data[position + 1] + 108, position + 2

    if first <= 254:
        return -(first - 251) * 256 - data[position + 1] - 108, position + 2

    value = data[position + 1 : position + 5]

    return int.from_bytes(value, signed=True), position + 5
