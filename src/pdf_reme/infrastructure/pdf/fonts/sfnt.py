"""TrueType ve OpenType font programı. Ölçüleri ve harf adlarını HarfBuzz
okur; `cmap` tabloları ise ayrı ayrı gerektiği için burada ayrıştırılır
(HarfBuzz yalnızca en iyi Unicode tablosunu verir)."""

from functools import cached_property

import uharfbuzz as hb

from pdf_reme.infrastructure.pdf.fonts.font_stream import FontProgramError
from pdf_reme.infrastructure.pdf.fonts.outline import outline

_VERSIONS = (b"\x00\x01\x00\x00", b"true", b"OTTO")
_DIRECTORY_START = 12
_RECORD_BYTES = 16
_MAX_TABLES = 512
_MAX_SUBTABLES = 64
# Bir alt tablodan okunan en çok girdi.
_MAX_MAPPINGS = 200_000

# (platform, kodlama) çiftleri.
SYMBOL_CMAP, MAC_CMAP = (3, 0), (1, 0)
_UNICODE_CMAPS = ((3, 1), (3, 10), (0, 3), (0, 4), (0, 6), (0, 1), (0, 0))


class SfntProgram:
    def __init__(self, data: bytes) -> None:
        if data[:4] not in _VERSIONS:
            raise FontProgramError("sfnt sürümü desteklenmiyor.")

        self._tables = _tables(data)
        self._data = data
        self._face = hb.Face(hb.Blob(data))
        self._font = hb.Font(self._face)
        self.glyph_count = self._face.glyph_count

    def table(self, tag: bytes) -> bytes | None:
        place = self._tables.get(tag)

        return None if place is None else self._data[place[0] : sum(place)]

    def cmap(self, key: tuple[int, int]) -> dict[int, int]:
        """Koddan harf sırasına; tablo yoksa veya okunamıyorsa boş."""
        offset = self._subtables.get(key)

        if offset is None:
            return {}

        if key not in self._cmaps:
            try:
                mapping = _mapping(self._subtables_data, offset)
            except (FontProgramError, IndexError):
                mapping = {}

            self._cmaps[key] = {
                code: gid
                for code, gid in mapping.items()
                if 0 < gid < self.glyph_count
            }

        return self._cmaps[key]

    @cached_property
    def unicode_cmap(self) -> dict[int, int]:
        for key in _UNICODE_CMAPS:
            if mapping := self.cmap(key):
                return mapping

        return {}

    @cached_property
    def unicode_of_glyph(self) -> dict[int, list[str]]:
        result: dict[int, list[str]] = {}

        for code, gid in sorted(self.unicode_cmap.items()):
            result.setdefault(gid, []).append(chr(min(code, 0x10FFFF)))

        return result

    def glyph_name(self, gid: int) -> str | None:
        if not 0 <= gid < self.glyph_count:
            return None

        name = self._font.glyph_to_string(gid)

        # HarfBuzz adı olmayan harfe `gidN` der.
        return None if name == f"gid{gid}" else name

    def glyph_by_name(self, name: str) -> int | None:
        return self._glyphs_by_name.get(name)

    def advance(self, gid: int) -> float | None:
        if not 0 <= gid < self.glyph_count:
            return None

        return self._font.get_glyph_h_advance(gid) / self._face.upem

    def is_blank(self, gid: int) -> bool:
        if not 0 <= gid < self.glyph_count:
            return True

        extents = self._font.get_glyph_extents(gid)

        return extents is None or not (extents.width or extents.height)

    def drawing(self, gid: int) -> object:
        """Aynı görünen harflerde eşit olan değer."""
        return outline(self._font, gid)

    @cached_property
    def _glyphs_by_name(self) -> dict[str, int]:
        names: dict[str, int] = {}

        for gid in range(self.glyph_count):
            if name := self.glyph_name(gid):
                names.setdefault(name, gid)

        return names

    @cached_property
    def _subtables_data(self) -> bytes:
        return self.table(b"cmap") or b""

    @cached_property
    def _subtables(self) -> dict[tuple[int, int], int]:
        data = self._subtables_data
        result = {}

        for index in range(min(int.from_bytes(data[2:4]), _MAX_SUBTABLES)):
            record = data[4 + 8 * index : 12 + 8 * index]

            if len(record) == 8:
                key = int.from_bytes(record[:2]), int.from_bytes(record[2:4])
                result[key] = int.from_bytes(record[4:])

        return result

    @cached_property
    def _cmaps(self) -> dict[tuple[int, int], dict[int, int]]:
        return {}


def _tables(data: bytes) -> dict[bytes, tuple[int, int]]:
    count = int.from_bytes(data[4:6])

    if count > _MAX_TABLES:
        raise FontProgramError("Tablo sayısı aşırı.")

    result = {}

    for index in range(count):
        start = _DIRECTORY_START + index * _RECORD_BYTES
        record = data[start : start + _RECORD_BYTES]

        if len(record) != _RECORD_BYTES:
            raise FontProgramError("Tablo dizini yarım.")

        result[record[:4]] = (
            int.from_bytes(record[8:12]),
            int.from_bytes(record[12:]),
        )

    return result


def _uint(data: bytes, offset: int, size: int = 2) -> int:
    if offset < 0 or offset + size > len(data):
        raise FontProgramError("cmap verisi yarım.")

    return int.from_bytes(data[offset : offset + size])


def _mapping(data: bytes, offset: int) -> dict[int, int]:
    kind = _uint(data, offset)

    if kind == 0:
        return {code: _uint(data, offset + 6 + code, 1) for code in range(256)}

    if kind == 4:
        return _segmented(data, offset)

    if kind == 6:
        first, count = _uint(data, offset + 6), _uint(data, offset + 8)

        return {first + i: _uint(data, offset + 10 + 2 * i) for i in range(count)}

    if kind == 12:
        return _grouped(data, offset)

    raise FontProgramError("cmap biçimi desteklenmiyor.")


def _segmented(data: bytes, offset: int) -> dict[int, int]:
    size = _uint(data, offset + 6)
    ends = offset + 14
    starts, deltas, ranges = (ends + size * step + 2 for step in (1, 2, 3))
    result: dict[int, int] = {}
    total = 0

    for segment in range(0, size, 2):
        first, last = _uint(data, starts + segment), _uint(data, ends + segment)
        delta = _uint(data, deltas + segment)
        place = _uint(data, ranges + segment)
        total += max(last - first + 1, 0)

        if total > _MAX_MAPPINGS:
            raise FontProgramError("cmap aşırı büyük.")

        for code in range(first, last + 1):
            if not place:
                result[code] = (code + delta) & 0xFFFF
            elif gid := _uint(data, ranges + segment + place + 2 * (code - first)):
                result[code] = (gid + delta) & 0xFFFF

    return result


def _grouped(data: bytes, offset: int) -> dict[int, int]:
    result: dict[int, int] = {}
    total = 0

    for index in range(_uint(data, offset + 12, 4)):
        group = offset + 16 + 12 * index
        first, last, gid = (_uint(data, group + 4 * i, 4) for i in range(3))
        total += max(last - first + 1, 0)

        if total > _MAX_MAPPINGS:
            raise FontProgramError("cmap aşırı büyük.")

        result.update(zip(range(first, last + 1), range(gid, gid + last - first + 1)))

    return result
