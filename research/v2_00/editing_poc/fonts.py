"""PDF fontu: kod → karakter ve genişlik; karakter → güvenle yazılabilir
kod."""

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterator
from functools import cached_property

import pikepdf
import uharfbuzz as hb
from pikepdf import Array, Dictionary, Name, Stream

# Prototip kolaylığı: pypdf'in iç tabloları. Üründe kendi tablomuz olmalı.
from pypdf._codecs import adobe_glyphs, charset_encoding, std
from pypdf._codecs.core_font_metrics import CORE_FONT_METRICS

_GLYPH_SPACE = 1000
_DEFAULT_CID_WIDTH = 1000
_MAX_CMAP_BYTES = 4 * 1024 * 1024
_MAX_CMAP_ENTRIES = 0x10000
# Birleşik harfin (ﬃ gibi) karşılığı birkaç karakterdir.
_MAX_CMAP_TEXT_DIGITS = 128
_DEFAULT_ASCENT, _DEFAULT_DESCENT = 0.75, -0.25
_FIXED_PITCH, _SERIF, _SYMBOLIC = 1, 2, 4
# Sözlükteki genişlik, font dosyasındakiyle bu kadar uyuşmalıdır.
_WIDTH_TOLERANCE = 0.02
_PROGRAM_KEYS = ("/FontFile", "/FontFile2", "/FontFile3")
# Kendi kodlaması olan standart fontlar.
_PICTORIAL_FONTS = frozenset({"Symbol", "ZapfDingbats"})
_BLOCK = re.compile(rb"begin(bfchar|bfrange)")
_HEX = rb"<([0-9A-Fa-f\s]*)>"
_CHAR = re.compile(_HEX + rb"\s*" + _HEX)
_RANGE = re.compile(
    _HEX + rb"\s*" + _HEX + rb"\s*(?:" + _HEX + rb"|\[([^\[\]]*)\])"
)
_TOKEN = re.compile(_HEX)
_CONTROL_CATEGORIES = frozenset({"Cc", "Cn", "Co", "Cs"})


class PdfFont:
    """Bir font kaynağı. `problem`, metni okumayı veya yazmayı engelleyen
    durumun adıdır."""

    def __init__(self, resource) -> None:
        self.resource = resource
        self.subtype = str(resource.get("/Subtype", "")).lstrip("/")
        self.name = str(resource.get("/BaseFont", "")).lstrip("/")
        self.is_composite = self.subtype == "Type0"
        self.is_type3 = self.subtype == "Type3"
        self.code_size = 2 if self.is_composite else 1
        self.problem: str | None = None
        self._descendant = resource

        if self.is_composite:
            self._descendant = resource["/DescendantFonts"][0]

            if str(resource.get("/Encoding", "")) != "/Identity-H":
                self.problem = "UNSUPPORTED_ENCODING"

        self._descriptor = self._descendant.get("/FontDescriptor", {})
        self._to_unicode = self._read_to_unicode()
        self._encoding = {} if self.is_composite else self._read_encoding()

        if self.is_type3:
            self.problem = "TYPE3_FONT"
        elif self.is_embedded and self._program is None and self._is_sfnt:
            self.problem = "DAMAGED_FONT"

        self._read_widths()
        self.ascent, self.descent = self._vertical_extent()

    @property
    def is_embedded(self) -> bool:
        return any(key in self._descriptor for key in _PROGRAM_KEYS)

    @property
    def is_bold(self) -> bool:
        return "bold" in self.name.lower()

    @property
    def is_serif(self) -> bool:
        return bool(self._flags & _SERIF) or self.name.startswith("Times")

    @property
    def is_fixed_pitch(self) -> bool:
        return bool(self._flags & _FIXED_PITCH) or self.name.startswith(
            "Courier"
        )

    @property
    def _flags(self) -> int:
        flags = self._descriptor.get("/Flags")

        return flags if isinstance(flags, int) else 0

    def has_conflicting_text(self, code: int) -> bool:
        """ToUnicode ile kodlama aynı kod için farklı karakter söylüyor."""
        mapped, encoded = self._to_unicode.get(code), self._encoding.get(code)

        return bool(mapped and encoded) and (
            unicodedata.normalize("NFKC", mapped)
            != unicodedata.normalize("NFKC", encoded)
        )

    def codes(self, data: bytes) -> Iterator[tuple[int, int]]:
        """(konum, kod); yarım kalan son bayt atlanır."""
        for at in range(0, len(data) - self.code_size + 1, self.code_size):
            yield at, int.from_bytes(data[at : at + self.code_size], "big")

    def text(self, code: int) -> str | None:
        """Karakterin Unicode karşılığı; bilinmiyorsa None."""
        value = self._to_unicode.get(code) or self._encoding.get(code)

        if not value or any(
            unicodedata.category(character) in _CONTROL_CATEGORIES
            or character == "\ufffd"
            for character in value
        ):
            return None

        return value

    def width(self, code: int) -> float:
        """Yazı boyutuna oranı."""
        if self.is_composite:
            return self._cid_width(code)

        return self._widths.get(code, self._missing_width)

    def encode(self, text: str, used: set[int]) -> bytes | None:
        """Metni bu fontla yazan kodlar; fontta karakterlerden birinin
        çizimi olduğu kanıtlanamıyorsa None. `used`: belgede bu fontla
        gerçekten kullanılmış kodlar.

        Karakterini yalnızca ToUnicode'un söylediği kod başka bir harf
        çiziyor olabilir ve bu dosyadan anlaşılamaz; böyle kodlar hiçbir
        izinle kullanılmaz, yeni metin yedek fontla yazılır."""
        if self.problem:
            return None

        result = b""

        for character in text:
            code = next(
                (
                    code
                    for code in self._codes_by_text.get(character, ())
                    if not self._draws_another(code, character)
                    and self._is_proven(code, character)
                    and (code in used or self._draws(code, character))
                ),
                None,
            )

            if code is None:
                return None

            result += code.to_bytes(self.code_size, "big")

        return result

    @cached_property
    def _codes_by_text(self) -> dict[str, list[int]]:
        result: dict[str, list[int]] = {}

        for code in sorted({*self._to_unicode, *self._encoding}):
            text = self.text(code)

            if text is not None:
                result.setdefault(text, []).append(code)

        return result

    @property
    def _is_sfnt(self) -> bool:
        return "/FontFile2" in self._descriptor

    @cached_property
    def _program(self) -> hb.Font | None:
        """Yalnızca TrueType/OpenType; diğerleri HarfBuzz ile açılamaz."""
        stream = self._descriptor.get("/FontFile2") or self._descriptor.get(
            "/FontFile3"
        )

        if not isinstance(stream, Stream):
            return None

        try:
            face = hb.Face(stream.read_bytes())
        except (pikepdf.PdfError, hb.HarfBuzzError):
            return None

        return hb.Font(face) if face.glyph_count else None

    def _draws_another(self, code: int, character: str) -> bool:
        """ToUnicode'un verdiği karakter ile kodun çizdiği harf farklı mı?"""
        if self.has_conflicting_text(code):
            return True

        if not self._draws_by_glyph_number or self._program is None:
            return False

        glyph = self._program.get_nominal_glyph(ord(character))

        return bool(glyph) and glyph != code

    def _is_proven(self, code: int, character: str) -> bool:
        """Karakteri ToUnicode dışında kodlama veya font dosyası da
        söylüyor mu?"""
        if self._encoding.get(code) == character:
            return True

        return (
            self._draws_by_glyph_number
            and self._program is not None
            and self._program.get_nominal_glyph(ord(character)) == code
        )

    @property
    def _draws_by_glyph_number(self) -> bool:
        return (
            self.is_composite
            and self._descendant.get("/Subtype") == Name.CIDFontType2
            and self._descendant.get("/CIDToGIDMap", Name.Identity)
            == Name.Identity
        )

    def _draws(self, code: int, character: str) -> bool:
        """Alt küme fontta kod tanımlı olsa da harfin çizimi olmayabilir."""
        if not self.is_composite and self._encoding.get(code) != character:
            # Karakteri yalnızca ToUnicode söylüyor.
            return False

        if not self.is_embedded:
            # Standart 14 fontu her görüntüleyici kendisi sağlar.
            return self.name in CORE_FONT_METRICS and code in self._widths

        if self._program is None or not self._has_width(code):
            return False

        if self.is_composite:
            if not self._draws_by_glyph_number:
                return False

            glyph = code
        elif self._flags & _SYMBOLIC:
            # Kod, fontun iç tablosuna göre çizilir; karakterden bulunamaz.
            return False
        else:
            glyph = self._program.get_nominal_glyph(ord(character))

        if not glyph or glyph >= self._program.face.glyph_count:
            return False

        advance = self._program.get_glyph_h_advance(glyph)

        if (
            abs(advance / self._program.face.upem - self.width(code))
            > _WIDTH_TOLERANCE
        ):
            return False

        extents = self._program.get_glyph_extents(glyph)

        return character.isspace() or bool(
            extents and extents.width and extents.height
        )

    def _read_to_unicode(self) -> dict[int, str]:
        stream = self.resource.get("/ToUnicode")

        if not isinstance(stream, Stream):
            return {}

        try:
            data = stream.read_bytes()
        except pikepdf.PdfError:
            return {}

        return {} if len(data) > _MAX_CMAP_BYTES else parse_to_unicode(data)

    def _read_encoding(self) -> dict[int, str]:
        value = self.resource.get("/Encoding")
        base, differences = value, ()

        if isinstance(value, Dictionary):
            base = value.get("/BaseEncoding")
            differences = value.get("/Differences", ())

        if self.name in _PICTORIAL_FONTS and not self.is_embedded:
            table = charset_encoding[f"/{self.name}"]
        elif base is None:
            # Gömülü fontun kendi kodlaması bilinmiyor.
            is_standard = not self.is_embedded and not self.is_type3
            table = std._std_encoding if is_standard else []
        else:
            table = charset_encoding.get(str(base), [])

        result = {
            code: text for code, text in enumerate(table) if text != "\x00"
        }
        code = 0

        for item in differences:
            if isinstance(item, Name):
                text = _glyph_text(str(item))
                result.pop(code, None)

                if text:
                    result[code] = text

                code += 1
            else:
                code = int(item)

        return result

    def _read_widths(self) -> None:
        self._widths: dict[int, float] = {}
        self._ranges: list[tuple[int, int, float]] = []
        scale = 1 / _GLYPH_SPACE

        if self.is_type3:
            scale = float(self.resource["/FontMatrix"][0])

        self._missing_width = (
            float(self._descriptor.get("/MissingWidth", 0)) * scale
        )

        if self.is_composite:
            self._read_cid_widths()
            return

        first = int(self.resource.get("/FirstChar", 0))

        for index, width in enumerate(self.resource.get("/Widths", ())):
            self._widths[first + index] = float(width) * scale

        if not self._widths:
            metrics = CORE_FONT_METRICS.get(self.name)

            if metrics is None:
                self.problem = "MISSING_WIDTHS"
                return

            for code, text in self._encoding.items():
                width = metrics.character_widths.get(text)

                if width is not None:
                    self._widths[code] = width * scale

    def _read_cid_widths(self) -> None:
        self._default_width = (
            float(self._descendant.get("/DW", _DEFAULT_CID_WIDTH))
            / _GLYPH_SPACE
        )
        items = list(self._descendant.get("/W", ()))
        at = 0

        while at + 1 < len(items):
            first = int(items[at])

            if isinstance(items[at + 1], Array):
                for index, width in enumerate(items[at + 1]):
                    self._widths[first + index] = float(width) / _GLYPH_SPACE

                at += 2
            elif at + 2 < len(items):
                # Aralık açılmaz: bozuk dosyada milyarlarca kod olabilir.
                self._ranges.append(
                    (
                        first,
                        int(items[at + 1]),
                        float(items[at + 2]) / _GLYPH_SPACE,
                    )
                )
                at += 3
            else:
                break

        self._ranges.sort()

    def _cid_width(self, code: int) -> float:
        width = self._widths.get(code)

        if width is not None:
            return width

        index = bisect_right(self._ranges, code, key=lambda item: item[0])

        if index and code <= self._ranges[index - 1][1]:
            return self._ranges[index - 1][2]

        return self._default_width

    def _has_width(self, code: int) -> bool:
        return self.is_composite or code in self._widths

    def _vertical_extent(self) -> tuple[float, float]:
        if self.is_type3:
            matrix = [float(value) for value in self.resource["/FontMatrix"]]
            box = [float(value) for value in self.resource["/FontBBox"]]
            low, high = sorted((box[1] * matrix[3], box[3] * matrix[3]))
        else:
            high = float(self._descriptor.get("/Ascent", 0)) / _GLYPH_SPACE
            low = float(self._descriptor.get("/Descent", 0)) / _GLYPH_SPACE

        # Bazı üreticiler alt uzantıyı artı değerle yazar.
        low = -abs(low)

        if not 0 < high < 3 or low < -2:
            return _DEFAULT_ASCENT, _DEFAULT_DESCENT

        return high, low


def parse_to_unicode(data: bytes) -> dict[int, str]:
    """Boş sözlük: tablo yok veya gerçek bir fontunkinden büyük."""
    result: dict[int, str] = {}
    budget = _MAX_CMAP_ENTRIES

    for kind, body in _cmap_blocks(data):
        if kind == b"bfchar":
            entries = _CHAR.findall(body)
            budget -= len(entries)
            result.update(
                (_number(code), _utf16(text))
                for code, text in entries
                if len(text) <= _MAX_CMAP_TEXT_DIGITS
            )
            continue

        for first, last, text, texts in _RANGE.findall(body):
            start = _number(first)
            count = _number(last) - start + 1
            # Aynı aralık yinelense de iş sınırlı kalır.
            budget -= max(1, count)

            if budget < 0:
                return {}

            result.update(_range_texts(start, count, text, texts))

    return result if budget >= 0 else {}


def _cmap_blocks(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    end = 0

    while (match := _BLOCK.search(data, end)) is not None:
        end = data.find(b"end" + match[1], match.end())

        if end < 0:
            return

        yield match[1], data[match.end() : end]


def _range_texts(
    first: int, count: int, text: bytes, texts: bytes
) -> Iterator[tuple[int, str]]:
    if texts:
        for code, item in zip(
            range(first, first + count), _TOKEN.findall(texts)
        ):
            if len(item) <= _MAX_CMAP_TEXT_DIGITS:
                yield code, _utf16(item)

        return

    start = _utf16(text) if len(text) <= _MAX_CMAP_TEXT_DIGITS else ""

    if not start:
        return

    last = min(count, 0x110000 - ord(start[-1]))

    for step in range(last):
        yield first + step, start[:-1] + chr(ord(start[-1]) + step)


def _number(digits: bytes) -> int:
    return int(b"".join(digits.split()) or b"0", 16)


def _utf16(digits: bytes) -> str:
    compact = b"".join(digits.split())
    value = bytes.fromhex((compact + b"0" * (len(compact) % 2)).decode())

    if len(value) == 1:
        value = b"\x00" + value

    return value.decode("utf-16-be", errors="replace")


def _glyph_text(name: str) -> str | None:
    """Harf adının karşılığı: Adobe listesi, `uniXXXX` ve `uXXXXX`."""
    known = adobe_glyphs.get(name)

    if known:
        return known

    match = re.fullmatch(r"/(?:uni([0-9A-F]{4})|u([0-9A-F]{4,6}))", name)

    if match is None:
        return None

    point = int(match[1] or match[2], 16)

    return chr(point) if point <= 0x10FFFF else None
