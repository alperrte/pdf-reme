"""Uygulamayla gelen TrueType yazı tiplerinin okunması ve yalnızca
kullanılan harflerle PDF'e gömülmesi."""

import struct
from functools import cache
from pathlib import Path

import pikepdf
from pikepdf import Array, Dictionary, Name

from pdf_reme.application.bates.errors import (
    BatesError,
    BatesErrorReason,
)
from pdf_reme.application.bates.layout import TextMetrics
from pdf_reme.application.bates.options import BatesFont

_FONT_DIRECTORY = Path(__file__).parents[3] / "resources" / "fonts"
_FAMILIES = {
    BatesFont.SANS: "LiberationSans",
    BatesFont.SERIF: "LiberationSerif",
    BatesFont.MONO: "LiberationMono",
}
_GLYPH_SPACE = 1000
# Gömülü fontun adı, alt küme olduğunu altı harfli bir etiketle belirtir.
_SUBSET_TAG = "PDFREM"
_CHECKSUM_MAGIC = 0xB1B0AFBA
# PDF'teki yazı tipi bayrakları.
_FIXED_PITCH, _SERIF, _NONSYMBOLIC = 1, 2, 32
_STEM_WIDTH = {False: 80, True: 140}
# TrueType bileşik harf bayrakları.
_WORD_ARGUMENTS = 0x0001
_ONE_SCALE = 0x0008
_MORE_COMPONENTS = 0x0020
_TWO_SCALES = 0x0040
_TWO_BY_TWO = 0x0080
_COPIED_TABLES = ("cvt ", "fpgm", "prep")


class TrueTypeFont:
    def __init__(self, family: BatesFont, bold: bool) -> None:
        self._family = family
        self._bold = bold
        self._name = f"{_FAMILIES[family]}-{'Bold' if bold else 'Regular'}"
        self._data = (_FONT_DIRECTORY / f"{self._name}.ttf").read_bytes()
        self._tables = self._read_directory()

        head, hhea = self._table("head"), self._table("hhea")
        self._units = struct.unpack_from(">H", head, 18)[0]
        self._box = struct.unpack_from(">4h", head, 36)
        self._ascent, self._descent = struct.unpack_from(">2h", hhea, 4)
        self._glyph_count = struct.unpack_from(
            ">H", self._table("maxp"), 4
        )[0]
        self._offsets = self._read_offsets(
            struct.unpack_from(">h", head, 50)[0]
        )
        self._metrics = self._read_metrics(
            struct.unpack_from(">H", hhea, 34)[0]
        )
        self._glyphs = self._read_character_map()

    def missing_characters(self, text: str) -> str:
        return "".join(
            dict.fromkeys(
                character
                for character in text
                if ord(character) not in self._glyphs
            )
        )

    def encode(self, text: str) -> bytes:
        """Identity-H kodlaması: harf numaraları, ikişer bayt."""
        return b"".join(struct.pack(">H", item) for item in self._ids(text))

    def measure(self, text: str) -> TextMetrics:
        width = sum(self._metrics[item][0] for item in self._ids(text))

        return TextMetrics(
            width / self._units,
            self._ascent / self._units,
            -self._descent / self._units,
        )

    def embed(self, pdf: pikepdf.Pdf, characters: str) -> pikepdf.Object:
        """Yalnızca `characters` harflerini taşıyan font nesnesi."""
        used = "".join(sorted(set(characters)))
        glyphs = dict(zip(self._ids(used), used))
        name = Name(f"/{_SUBSET_TAG}+{self._name}")
        program = self._subset(set(glyphs))
        file = pdf.make_stream(program, Length1=len(program))
        flags = _NONSYMBOLIC

        if self._family == BatesFont.SERIF:
            flags |= _SERIF
        elif self._family == BatesFont.MONO:
            flags |= _FIXED_PITCH

        descriptor = Dictionary(
            Type=Name.FontDescriptor,
            FontName=name,
            Flags=flags,
            FontBBox=Array([self._scaled(value) for value in self._box]),
            ItalicAngle=0,
            Ascent=self._scaled(self._ascent),
            Descent=self._scaled(self._descent),
            CapHeight=self._scaled(self._cap_height()),
            StemV=_STEM_WIDTH[self._bold],
            FontFile2=file,
        )
        widths = Array()

        for glyph in sorted(glyphs):
            widths.append(glyph)
            widths.append(Array([self._scaled(self._metrics[glyph][0])]))

        descendant = Dictionary(
            Type=Name.Font,
            Subtype=Name.CIDFontType2,
            BaseFont=name,
            CIDSystemInfo=Dictionary(
                Registry=b"Adobe", Ordering=b"Identity", Supplement=0
            ),
            FontDescriptor=pdf.make_indirect(descriptor),
            W=widths,
            CIDToGIDMap=Name.Identity,
        )

        return pdf.make_indirect(
            Dictionary(
                Type=Name.Font,
                Subtype=Name.Type0,
                BaseFont=name,
                Encoding=Name("/Identity-H"),
                DescendantFonts=Array([pdf.make_indirect(descendant)]),
                ToUnicode=pdf.make_stream(_unicode_map(glyphs)),
            )
        )

    def _ids(self, text: str) -> list[int]:
        missing = self.missing_characters(text)

        if missing:
            raise BatesError(
                BatesErrorReason.UNSUPPORTED_CHARACTER,
                f"Yazı tipi bu karakterleri içermiyor: {missing}",
            )

        return [self._glyphs[ord(character)] for character in text]

    def _scaled(self, value: int) -> int:
        return round(value * _GLYPH_SPACE / self._units)

    def _cap_height(self) -> int:
        """"H" harfinin üst sınırı."""
        return struct.unpack_from(
            ">h", self._outline(self._glyphs[ord("H")]), 8
        )[0]

    # ------------------------------------------------------------------
    # Dosyanın okunması
    # ------------------------------------------------------------------

    def _read_directory(self) -> dict[str, tuple[int, int]]:
        count = struct.unpack_from(">H", self._data, 4)[0]
        tables = {}

        for index in range(count):
            tag, _, offset, length = struct.unpack_from(
                ">4sIII", self._data, 12 + 16 * index
            )
            tables[tag.decode("ascii")] = (offset, length)

        return tables

    def _table(self, tag: str) -> bytes:
        offset, length = self._tables[tag]

        return self._data[offset : offset + length]

    def _read_offsets(self, is_long: int) -> tuple[int, ...]:
        count = self._glyph_count + 1

        if is_long:
            return struct.unpack_from(f">{count}I", self._table("loca"))

        return tuple(
            2 * value
            for value in struct.unpack_from(
                f">{count}H", self._table("loca")
            )
        )

    def _read_metrics(self, full_count: int) -> list[tuple[int, int]]:
        """(ilerleme genişliği, sol boşluk). Son genişlik, listede
        yalnızca sol boşluğu olan harfler için de geçerlidir."""
        table = self._table("hmtx")
        values = struct.unpack_from(f">{'Hh' * full_count}", table)
        metrics = list(zip(values[::2], values[1::2]))
        rest = self._glyph_count - full_count
        bearings = struct.unpack_from(f">{rest}h", table, 4 * full_count)

        return metrics + [(metrics[-1][0], value) for value in bearings]

    def _read_character_map(self) -> dict[int, int]:
        """Windows Unicode tablosu (biçim 4)."""
        table = self._table("cmap")

        for index in range(struct.unpack_from(">H", table, 2)[0]):
            platform, encoding, start = struct.unpack_from(
                ">HHI", table, 4 + 8 * index
            )

            if (platform, encoding) == (3, 1):
                return _segment_map(table[start:])

        raise ValueError("Yazı tipinin karakter tablosu okunamadı.")

    def _outline(self, glyph: int) -> bytes:
        return self._table("glyf")[
            self._offsets[glyph] : self._offsets[glyph + 1]
        ]

    # ------------------------------------------------------------------
    # Alt küme
    # ------------------------------------------------------------------

    def _subset(self, glyphs: set[int]) -> bytes:
        """Harf numaraları korunur: kullanılmayanların çizimi boşalır,
        son kullanılandan sonrası atılır."""
        kept = self._with_components(glyphs | {0})
        count = max(kept) + 1
        outlines = []
        offsets = [0]

        for glyph in range(count):
            outline = self._outline(glyph) if glyph in kept else b""
            outlines.append(outline)
            offsets.append(offsets[-1] + len(outline))

        head = bytearray(self._table("head"))
        struct.pack_into(">I", head, 8, 0)
        struct.pack_into(">h", head, 50, 1)
        hhea = bytearray(self._table("hhea"))
        struct.pack_into(">H", hhea, 34, count)
        maxp = bytearray(self._table("maxp"))
        struct.pack_into(">H", maxp, 4, count)
        tables = {
            "head": bytes(head),
            "hhea": bytes(hhea),
            "maxp": bytes(maxp),
            "hmtx": b"".join(
                struct.pack(">Hh", *self._metrics[glyph])
                if glyph in kept
                else bytes(4)
                for glyph in range(count)
            ),
            "loca": struct.pack(f">{count + 1}I", *offsets),
            "glyf": b"".join(outlines),
            **{
                tag: self._table(tag)
                for tag in _COPIED_TABLES
                if tag in self._tables
            },
        }

        return _font_file(tables)

    def _with_components(self, glyphs: set[int]) -> set[int]:
        """"Ğ" gibi harfler başka harflerin çizimlerinden oluşur."""
        kept: set[int] = set()
        pending = list(glyphs)

        while pending:
            glyph = pending.pop()

            if glyph not in kept:
                kept.add(glyph)
                pending.extend(_components(self._outline(glyph)))

        return kept


@cache
def load_font(family: BatesFont, bold: bool) -> TrueTypeFont:
    return TrueTypeFont(family, bold)


def _segment_map(table: bytes) -> dict[int, int]:
    count = struct.unpack_from(">H", table, 6)[0] // 2
    ends = struct.unpack_from(f">{count}H", table, 14)
    starts = struct.unpack_from(f">{count}H", table, 16 + 2 * count)
    deltas = struct.unpack_from(f">{count}H", table, 16 + 4 * count)
    ranges_at = 16 + 6 * count
    ranges = struct.unpack_from(f">{count}H", table, ranges_at)
    glyphs = {}

    for index, (start, end) in enumerate(zip(starts, ends)):
        for code in range(start, min(end, 0xFFFE) + 1):
            glyph = code

            if ranges[index]:
                glyph = struct.unpack_from(
                    ">H",
                    table,
                    ranges_at + 2 * index + ranges[index] + 2 * (code - start),
                )[0]

                if glyph == 0:
                    continue

            glyph = (glyph + deltas[index]) & 0xFFFF

            if glyph:
                glyphs[code] = glyph

    return glyphs


def _components(outline: bytes) -> list[int]:
    if not outline or struct.unpack_from(">h", outline)[0] >= 0:
        return []

    glyphs = []
    position = 10
    flags = _MORE_COMPONENTS

    while flags & _MORE_COMPONENTS:
        flags, glyph = struct.unpack_from(">HH", outline, position)
        glyphs.append(glyph)
        position += 8 if flags & _WORD_ARGUMENTS else 6

        if flags & _ONE_SCALE:
            position += 2
        elif flags & _TWO_SCALES:
            position += 4
        elif flags & _TWO_BY_TWO:
            position += 8

    return glyphs


def _font_file(tables: dict[str, bytes]) -> bytes:
    count = len(tables)
    power = count.bit_length() - 1
    search = 16 << power
    header = struct.pack(
        ">IHHHH", 0x00010000, count, search, power, 16 * count - search
    )
    directory, body = b"", b""
    start = len(header) + 16 * count
    head_at = 0

    for tag, data in sorted(tables.items()):
        if tag == "head":
            head_at = start + len(body)

        directory += struct.pack(
            ">4sIII",
            tag.encode("ascii"),
            _checksum(data),
            start + len(body),
            len(data),
        )
        body += data + bytes(-len(data) % 4)

    file = bytearray(header + directory + body)
    struct.pack_into(
        ">I", file, head_at + 8, (_CHECKSUM_MAGIC - _checksum(file)) & 0xFFFFFFFF
    )

    return bytes(file)


def _checksum(data: bytes) -> int:
    padded = bytes(data) + bytes(-len(data) % 4)

    return sum(struct.unpack(f">{len(padded) // 4}I", padded)) & 0xFFFFFFFF


def _unicode_map(glyphs: dict[int, str]) -> bytes:
    """Seçilen ve aranan metnin doğru harflere dönmesini sağlar."""
    lines = [
        f"<{glyph:04X}> <{character.encode('utf-16-be').hex().upper()}>"
        for glyph, character in sorted(glyphs.items())
    ]
    # Bir blokta en çok 100 satır olabilir.
    blocks = [lines[at : at + 100] for at in range(0, len(lines), 100)]
    body = "\n".join(
        f"{len(block)} beginbfchar\n" + "\n".join(block) + "\nendbfchar"
        for block in blocks
    )

    return (
        "/CIDInit /ProcSet findresource begin\n"
        "12 dict begin\nbegincmap\n"
        "/CIDSystemInfo <</Registry (Adobe) /Ordering (UCS) "
        "/Supplement 0>> def\n"
        "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        f"{body}\n"
        "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    ).encode("ascii")
