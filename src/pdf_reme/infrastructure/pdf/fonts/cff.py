"""CFF (Type 2) font programı: harf adları, yerleşik kodlama, genişlikler ve
CID eşlemesi (Adobe Technical Note 5176 ve 5177)."""

from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise

from pdf_reme.infrastructure.pdf.fonts.encodings import ENCODINGS, STANDARD
from pdf_reme.infrastructure.pdf.fonts.font_stream import (
    PROGRAM_ERRORS,
    FontProgramError,
)

# Ek A'daki 391 standart ad; SID sırasıyla.
_STANDARD_STRINGS = (".notdef", "space", "exclam", "quotedbl", "numbersign", "dollar", "percent", "ampersand", "quoteright", "parenleft", "parenright", "asterisk", "plus", "comma", "hyphen", "period", "slash", "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "colon", "semicolon", "less", "equal", "greater", "question", "at", "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O", "P", "Q", "R", "S", "T", "U", "V", "W", "X", "Y", "Z", "bracketleft", "backslash", "bracketright", "asciicircum", "underscore", "quoteleft", "a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m", "n", "o", "p", "q", "r", "s", "t", "u", "v", "w", "x", "y", "z", "braceleft", "bar", "braceright", "asciitilde", "exclamdown", "cent", "sterling", "fraction", "yen", "florin", "section", "currency", "quotesingle", "quotedblleft", "guillemotleft", "guilsinglleft", "guilsinglright", "fi", "fl", "endash", "dagger", "daggerdbl", "periodcentered", "paragraph", "bullet", "quotesinglbase", "quotedblbase", "quotedblright", "guillemotright", "ellipsis", "perthousand", "questiondown", "grave", "acute", "circumflex", "tilde", "macron", "breve", "dotaccent", "dieresis", "ring", "cedilla", "hungarumlaut", "ogonek", "caron", "emdash", "AE", "ordfeminine", "Lslash", "Oslash", "OE", "ordmasculine", "ae", "dotlessi", "lslash", "oslash", "oe", "germandbls", "onesuperior", "logicalnot", "mu", "trademark", "Eth", "onehalf", "plusminus", "Thorn", "onequarter", "divide", "brokenbar", "degree", "thorn", "threequarters", "twosuperior", "registered", "minus", "eth", "multiply", "threesuperior", "copyright", "Aacute", "Acircumflex", "Adieresis", "Agrave", "Aring", "Atilde", "Ccedilla", "Eacute", "Ecircumflex", "Edieresis", "Egrave", "Iacute", "Icircumflex", "Idieresis", "Igrave", "Ntilde", "Oacute", "Ocircumflex", "Odieresis", "Ograve", "Otilde", "Scaron", "Uacute", "Ucircumflex", "Udieresis", "Ugrave", "Yacute", "Ydieresis", "Zcaron", "aacute", "acircumflex", "adieresis", "agrave", "aring", "atilde", "ccedilla", "eacute", "ecircumflex", "edieresis", "egrave", "iacute", "icircumflex", "idieresis", "igrave", "ntilde", "oacute", "ocircumflex", "odieresis", "ograve", "otilde", "scaron", "uacute", "ucircumflex", "udieresis", "ugrave", "yacute", "ydieresis", "zcaron", "exclamsmall", "Hungarumlautsmall", "dollaroldstyle", "dollarsuperior", "ampersandsmall", "Acutesmall", "parenleftsuperior", "parenrightsuperior", "twodotenleader", "onedotenleader", "zerooldstyle", "oneoldstyle", "twooldstyle", "threeoldstyle", "fouroldstyle", "fiveoldstyle", "sixoldstyle", "sevenoldstyle", "eightoldstyle", "nineoldstyle", "commasuperior", "threequartersemdash", "periodsuperior", "questionsmall", "asuperior", "bsuperior", "centsuperior", "dsuperior", "esuperior", "isuperior", "lsuperior", "msuperior", "nsuperior", "osuperior", "rsuperior", "ssuperior", "tsuperior", "ff", "ffi", "ffl", "parenleftinferior", "parenrightinferior", "Circumflexsmall", "hyphensuperior", "Gravesmall", "Asmall", "Bsmall", "Csmall", "Dsmall", "Esmall", "Fsmall", "Gsmall", "Hsmall", "Ismall", "Jsmall", "Ksmall", "Lsmall", "Msmall", "Nsmall", "Osmall", "Psmall", "Qsmall", "Rsmall", "Ssmall", "Tsmall", "Usmall", "Vsmall", "Wsmall", "Xsmall", "Ysmall", "Zsmall", "colonmonetary", "onefitted", "rupiah", "Tildesmall", "exclamdownsmall", "centoldstyle", "Lslashsmall", "Scaronsmall", "Zcaronsmall", "Dieresissmall", "Brevesmall", "Caronsmall", "Dotaccentsmall", "Macronsmall", "figuredash", "hypheninferior", "Ogoneksmall", "Ringsmall", "Cedillasmall", "questiondownsmall", "oneeighth", "threeeighths", "fiveeighths", "seveneighths", "onethird", "twothirds", "zerosuperior", "foursuperior", "fivesuperior", "sixsuperior", "sevensuperior", "eightsuperior", "ninesuperior", "zeroinferior", "oneinferior", "twoinferior", "threeinferior", "fourinferior", "fiveinferior", "sixinferior", "seveninferior", "eightinferior", "nineinferior", "centinferior", "dollarinferior", "periodinferior", "commainferior", "Agravesmall", "Aacutesmall", "Acircumflexsmall", "Atildesmall", "Adieresissmall", "Aringsmall", "AEsmall", "Ccedillasmall", "Egravesmall", "Eacutesmall", "Ecircumflexsmall", "Edieresissmall", "Igravesmall", "Iacutesmall", "Icircumflexsmall", "Idieresissmall", "Ethsmall", "Ntildesmall", "Ogravesmall", "Oacutesmall", "Ocircumflexsmall", "Otildesmall", "Odieresissmall", "OEsmall", "Oslashsmall", "Ugravesmall", "Uacutesmall", "Ucircumflexsmall", "Udieresissmall", "Yacutesmall", "Thornsmall", "Ydieresissmall", "001.000", "001.001", "001.002", "001.003", "Black", "Bold", "Book", "Light", "Medium", "Regular", "Roman", "Semibold")
# StandardEncoding'de tanımlı kodlar sırayla SID 1'den başlayan adları alır.
STANDARD_NAMES = dict(
    zip(sorted(ENCODINGS[STANDARD]), _STANDARD_STRINGS[1:], strict=False)
)
_ISO_ADOBE_GLYPHS = 229
_STANDARD_ENCODING, _EXPERT_ENCODING = 0, 1
_PREDEFINED_CHARSETS = (0, 1, 2)
_SUPPLEMENT = 0x80
_MAX_GLYPHS = 65_535
_MAX_DICT_OPERANDS = 48
# Tek harfin programında izlenen en çok işlem ve iç içe alt program.
_MAX_STEPS = 10_000
_MAX_CALLS = 10
_DEFAULT_SCALE = 0.001

# DICT işleçleri; iki baytlıklar 1200 eklenerek yazılır.
_CHARSET, _ENCODING, _CHAR_STRINGS, _PRIVATE = 15, 16, 17, 18
_SUBRS, _DEFAULT_WIDTH, _NOMINAL_WIDTH = 19, 20, 21
_CHARSTRING_TYPE, _FONT_MATRIX = 1206, 1207
_ROS, _FD_ARRAY, _FD_SELECT = 1230, 1236, 1237

# Type 2 işleçleri.
_STEMS = frozenset({1, 3, 18, 23})
_MASKS = frozenset({19, 20})
_DRAWING = frozenset({5, 6, 7, 8, 24, 25, 26, 27, 30, 31})
_FLEX = frozenset({34, 35, 36, 37})
# Artık etkisi olmayan eski işleç.
_DOT_SECTION = 0
_VMOVETO, _CALLSUBR, _RETURN, _ESCAPE, _ENDCHAR = 4, 10, 11, 12, 14
_RMOVETO, _HMOVETO, _SHORT_INT, _CALLGSUBR = 21, 22, 28, 29
_FIRST_NUMBER = 32


@dataclass(frozen=True, slots=True)
class _Widths:
    default: float
    nominal: float
    subrs: list[bytes]
    scale: float


class CffProgram:
    """Bozuk yapı için FontProgramError verir. Harf programları yalnızca
    sorulduklarında yorumlanır."""

    def __init__(self, data: bytes) -> None:
        if _uint(data, 0, 1) != 1:
            raise FontProgramError("CFF sürümü desteklenmiyor.")

        _, offset = _index(data, _uint(data, 2, 1))
        tops, offset = _index(data, offset)
        strings, offset = _index(data, offset)
        self._global_subrs, _ = _index(data, offset)

        if not tops:
            raise FontProgramError("Top DICT yok.")

        top = _dictionary(tops[0])
        self._data = data
        self._strings = strings
        self._top = top
        self.is_cid = _ROS in top
        self._char_strings, _ = _index(data, _operand(top, _CHAR_STRINGS))
        self.glyph_count = len(self._char_strings)
        self._ids = _charset(data, int(top.get(_CHARSET, [0])[0]), self.glyph_count)
        self._runs: dict[int, tuple[float | None, bool]] = {}

    @cached_property
    def encoding(self) -> dict[int, str]:
        """Yerleşik kodlama: koddan harf adına."""
        offset = int(self._top.get(_ENCODING, [_STANDARD_ENCODING])[0])

        if self.is_cid or offset == _EXPERT_ENCODING:
            return {}

        if offset == _STANDARD_ENCODING:
            return STANDARD_NAMES

        table = {}
        first = _uint(self._data, offset, 1)

        for code, gid in _encoded_glyphs(self._data, offset):
            if name := self.glyph_name(gid):
                table[code] = name

        if first & _SUPPLEMENT:
            for code, sid in _supplements(self._data, offset):
                if name := self._string(sid):
                    table[code] = name

        return table

    def glyph_name(self, gid: int) -> str | None:
        if self.is_cid or self._ids is None or not 0 <= gid < len(self._ids):
            return None

        return self._string(self._ids[gid])

    def glyph_by_name(self, name: str) -> int | None:
        return self._glyphs_by_name.get(name)

    def glyph_of_cid(self, cid: int) -> int | None:
        """CID anahtarlı olmayan programda CID, harf sırasıdır (9.7.4.2)."""
        if not self.is_cid:
            return cid if 0 <= cid < self.glyph_count else None

        return self._glyphs_by_cid.get(cid)

    def advance(self, gid: int) -> float | None:
        """Yazı boyutuna oranla ilerleme."""
        return self._run(gid)[0]

    def is_blank(self, gid: int) -> bool:
        """Çizdiği kanıtlanamayan harf boş sayılır."""
        return not self._run(gid)[1]

    def drawing(self, gid: int) -> object:
        """Aynı görünen harflerde eşit olan değer. Alt programlar harfin
        sözlüğüne bağlıdır."""
        dictionary = self._font_dictionaries[1][gid] if self.is_cid else 0

        return dictionary, self._char_strings[gid]

    @cached_property
    def _glyphs_by_name(self) -> dict[str, int]:
        names: dict[str, int] = {}

        for gid in range(self.glyph_count):
            if name := self.glyph_name(gid):
                names.setdefault(name, gid)

        return names

    @cached_property
    def _glyphs_by_cid(self) -> dict[int, int]:
        return {cid: gid for gid, cid in enumerate(self._ids or ())}

    def _string(self, sid: int) -> str | None:
        if sid < len(_STANDARD_STRINGS):
            return _STANDARD_STRINGS[sid]

        index = sid - len(_STANDARD_STRINGS)

        if index >= len(self._strings):
            return None

        return self._strings[index].decode("latin-1")

    def _run(self, gid: int) -> tuple[float | None, bool]:
        if not 0 <= gid < self.glyph_count:
            return None, False

        if gid not in self._runs:
            try:
                self._runs[gid] = self._interpret(gid)
            except PROGRAM_ERRORS:
                self._runs[gid] = None, False

        return self._runs[gid]

    def _interpret(self, gid: int) -> tuple[float, bool]:
        if self._top.get(_CHARSTRING_TYPE, [2])[0] != 2:
            raise FontProgramError("Harf programı Type 2 değil.")

        widths = self._widths_of(gid)
        width, draws = _trace(
            self._char_strings[gid], widths.subrs, self._global_subrs
        )
        value = widths.default if width is None else widths.nominal + width

        return value * widths.scale, draws

    def _widths_of(self, gid: int) -> _Widths:
        if not self.is_cid:
            return self._private_widths(self._top, _matrix(self._top))

        dictionaries, select = self._font_dictionaries
        font = dictionaries[select[gid]]
        scale = _matrix(font)

        if _FONT_MATRIX not in font:
            scale = _matrix(self._top)
        elif _FONT_MATRIX in self._top:
            scale *= _matrix(self._top)

        return self._private_widths(font, scale)

    @cached_property
    def _font_dictionaries(self) -> tuple[list[dict], list[int]]:
        items, _ = _index(self._data, _operand(self._top, _FD_ARRAY))
        select = _fd_select(
            self._data, _operand(self._top, _FD_SELECT), self.glyph_count
        )

        return [_dictionary(item) for item in items], select

    def _private_widths(self, font: dict, scale: float) -> _Widths:
        size, offset = (int(value) for value in font.get(_PRIVATE, (0, 0)))
        private = _dictionary(self._data[offset : offset + size])
        subrs = []

        if _SUBRS in private:
            subrs, _ = _index(self._data, offset + _operand(private, _SUBRS))

        return _Widths(
            private.get(_DEFAULT_WIDTH, [0])[0],
            private.get(_NOMINAL_WIDTH, [0])[0],
            subrs,
            scale,
        )


def _uint(data: bytes, offset: int, size: int) -> int:
    if offset < 0 or offset + size > len(data):
        raise FontProgramError("CFF verisi yarım.")

    return int.from_bytes(data[offset : offset + size])


def _index(data: bytes, offset: int) -> tuple[list[bytes], int]:
    """INDEX yapısının öğeleri ve ondan sonraki konum."""
    count = _uint(data, offset, 2)

    if not count:
        return [], offset + 2

    size = _uint(data, offset + 2, 1)

    if not 1 <= size <= 4:
        raise FontProgramError("INDEX ofset boyu geçersiz.")

    start = offset + 3
    base = start + (count + 1) * size - 1
    offsets = [_uint(data, start + i * size, size) for i in range(count + 1)]

    if offsets != sorted(offsets) or offsets[0] < 1 or base + offsets[-1] > len(data):
        raise FontProgramError("INDEX ofsetleri geçersiz.")

    items = [
        data[base + first : base + last]
        for first, last in pairwise(offsets)
    ]

    return items, base + offsets[-1]


def _dictionary(data: bytes) -> dict[int, list[float]]:
    result: dict[int, list[float]] = {}
    operands: list[float] = []
    position = 0

    while position < len(data):
        first = data[position]

        if first <= 21:
            if first == _ESCAPE:
                first = 1200 + _uint(data, position + 1, 1)
                position += 1

            result[first] = operands
            operands = []
            position += 1
        else:
            value, position = _dictionary_number(data, position)
            operands.append(value)

        if len(operands) > _MAX_DICT_OPERANDS:
            raise FontProgramError("DICT işleneni çok.")

    return result


def _dictionary_number(data: bytes, position: int) -> tuple[float, int]:
    first = data[position]

    if first == _SHORT_INT:
        return _signed(data, position + 1, 2), position + 3

    if first == 29:
        return _signed(data, position + 1, 4), position + 5

    if first == 30:
        return _real(data, position + 1)

    return _short_number(data, position)


def _signed(data: bytes, offset: int, size: int) -> int:
    value = _uint(data, offset, size)

    return value - (1 << 8 * size) if value >> (8 * size - 1) else value


def _short_number(data: bytes, position: int) -> tuple[int, int]:
    """DICT ile harf programında ortak olan bir ve iki baytlık sayılar."""
    first = data[position]

    if _FIRST_NUMBER <= first <= 246:
        return first - 139, position + 1

    if 247 <= first <= 250:
        return (first - 247) * 256 + _uint(data, position + 1, 1) + 108, position + 2

    if 251 <= first <= 254:
        return -(first - 251) * 256 - _uint(data, position + 1, 1) - 108, position + 2

    raise FontProgramError("Sayı kodu geçersiz.")


def _real(data: bytes, position: int) -> tuple[float, int]:
    """İkili kodlu ondalık sayı; 0xf yarım baytı sonu gösterir."""
    symbols = (*"0123456789.", "E", "E-", "", "-", None)
    text = []

    while position < len(data) and len(text) <= 64:
        for half in (data[position] >> 4, data[position] & 0x0F):
            if symbols[half] is None:
                try:
                    return float("".join(text)), position + 1
                except ValueError as error:
                    raise FontProgramError("Ondalık sayı geçersiz.") from error

            text.append(symbols[half])

        position += 1

    raise FontProgramError("Ondalık sayı bitmiyor.")


def _operand(dictionary: dict, operator: int) -> int:
    values = dictionary.get(operator)

    if not values:
        raise FontProgramError("Gerekli DICT girdisi yok.")

    return int(values[0])


def _matrix(dictionary: dict) -> float:
    values = dictionary.get(_FONT_MATRIX)

    return values[0] if values else _DEFAULT_SCALE


def _charset(data: bytes, offset: int, count: int) -> list[int] | None:
    """Harf sırasından SID veya CID'e. Uzman kümeleri okunmaz: None."""
    if not 0 < count <= _MAX_GLYPHS:
        raise FontProgramError("Harf sayısı geçersiz.")

    if offset in _PREDEFINED_CHARSETS:
        is_iso = offset == 0 and count <= _ISO_ADOBE_GLYPHS

        return list(range(count)) if is_iso else None

    kind = _uint(data, offset, 1)
    position = offset + 1

    if kind == 0:
        return [0] + [_uint(data, position + 2 * i, 2) for i in range(count - 1)]

    if kind not in (1, 2):
        raise FontProgramError("charset biçimi geçersiz.")

    ids = [0]

    while len(ids) < count:
        first = _uint(data, position, 2)
        left = _uint(data, position + 2, kind)
        position += 2 + kind
        ids.extend(range(first, first + left + 1))

    return ids[:count]


def _encoded_glyphs(data: bytes, offset: int) -> list[tuple[int, int]]:
    kind = _uint(data, offset, 1) & ~_SUPPLEMENT
    count = _uint(data, offset + 1, 1)

    if kind == 0:
        return [(_uint(data, offset + 2 + i, 1), i + 1) for i in range(count)]

    if kind != 1:
        raise FontProgramError("Encoding biçimi geçersiz.")

    result: list[tuple[int, int]] = []

    for index in range(count):
        first = _uint(data, offset + 2 + 2 * index, 1)
        left = _uint(data, offset + 3 + 2 * index, 1)
        gid = len(result) + 1
        result.extend((first + i, gid + i) for i in range(left + 1))

    return result


def _supplements(data: bytes, offset: int) -> list[tuple[int, int]]:
    kind = _uint(data, offset, 1) & ~_SUPPLEMENT
    count = _uint(data, offset + 1, 1)
    start = offset + 2 + count * (kind + 1)

    return [
        (_uint(data, start + 1 + 3 * i, 1), _uint(data, start + 2 + 3 * i, 2))
        for i in range(_uint(data, start, 1))
    ]


def _fd_select(data: bytes, offset: int, count: int) -> list[int]:
    kind = _uint(data, offset, 1)

    if kind == 0:
        return [_uint(data, offset + 1 + i, 1) for i in range(count)]

    if kind != 3:
        raise FontProgramError("FDSelect biçimi geçersiz.")

    select: list[int] = []

    for index in range(_uint(data, offset + 1, 2)):
        start = offset + 3 + 3 * index
        first, last = _uint(data, start, 2), _uint(data, start + 3, 2)

        if first != len(select) or not first <= last <= count:
            raise FontProgramError("FDSelect aralıkları geçersiz.")

        select.extend([_uint(data, start + 2, 1)] * (last - first))

    if len(select) != count:
        raise FontProgramError("FDSelect eksik.")

    return select


def _trace(
    code: bytes, subrs: list[bytes], global_subrs: list[bytes]
) -> tuple[float | None, bool]:
    """Harfin yazdığı genişlik farkı (yoksa None) ve bir şey çizip çizmediği.
    Genişlik ilk yığın boşaltan işlecin fazladan işlenenidir."""
    stack: list[float] = []
    frames = [(code, 0)]
    width: float | None = None
    is_width_read = False
    stems = 0

    for _ in range(_MAX_STEPS):
        program, position = frames.pop()
        operator = program[position]
        position += 1

        if operator >= _FIRST_NUMBER or operator == _SHORT_INT:
            value, position = _charstring_number(program, position - 1)
            stack.append(value)
            frames.append((program, position))

            if len(stack) > _MAX_DICT_OPERANDS:
                raise FontProgramError("Yığın taştı.")

            continue

        if operator in (_CALLSUBR, _CALLGSUBR):
            table = subrs if operator == _CALLSUBR else global_subrs
            frames.append((program, position))
            frames.append((_subroutine(table, stack), 0))

            if len(frames) > _MAX_CALLS:
                raise FontProgramError("Alt programlar çok derin.")

            continue

        if operator == _RETURN:
            continue

        if operator == _ESCAPE:
            if program[position] == _DOT_SECTION:
                stack.clear()
                frames.append((program, position + 1))
                continue

            if program[position] not in _FLEX:
                raise FontProgramError("Hesap işleci desteklenmiyor.")

            return width, True

        if operator in _DRAWING:
            return width, True

        if operator in _STEMS or operator in _MASKS:
            extra = len(stack) % 2
            stems += len(stack) // 2
        elif operator == _RMOVETO:
            extra = len(stack) > 2
        elif operator in (_HMOVETO, _VMOVETO):
            extra = len(stack) > 1
        elif operator == _ENDCHAR:
            extra = len(stack) in (1, 5)
        else:
            raise FontProgramError("Bilinmeyen harf işleci.")

        if extra and not is_width_read:
            width = stack[0]

        is_width_read = True

        if operator == _ENDCHAR:
            # Dört işlenen, iki harften birleşen aksanlı harftir.
            return width, len(stack) >= 4

        if operator in _MASKS:
            position += (stems + 7) // 8

        stack.clear()
        frames.append((program, position))

    raise FontProgramError("Harf programı bitmiyor.")


def _charstring_number(data: bytes, position: int) -> tuple[float, int]:
    first = data[position]

    if first == _SHORT_INT:
        return _signed(data, position + 1, 2), position + 3

    if first == 255:
        return _signed(data, position + 1, 4) / 65536, position + 5

    return _short_number(data, position)


def _subroutine(table: list[bytes], stack: list[float]) -> bytes:
    if not stack:
        raise FontProgramError("Alt program numarası yok.")

    bias = 107 if len(table) < 1240 else 1131 if len(table) < 33900 else 32768
    index = int(stack.pop()) + bias

    if not 0 <= index < len(table):
        raise FontProgramError("Alt program yok.")

    return table[index]
