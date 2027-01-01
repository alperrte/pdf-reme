"""Açıldığında belleği tüketecek akış taşıyan belgeleri tanır."""

import base64
import zlib
from collections.abc import Iterator

import pikepdf
from pikepdf import Name, Stream

from pdf_reme.infrastructure.pdf.pdf_values import single_item

MAX_STREAM_BYTES = 512 * 1024 * 1024
# Analiz sayfa içeriğini işleçlerine ayrıştırır; bu, açık boyutun
# yüz katından fazla bellek tutabilir.
MAX_CONTENT_BYTES = 64 * 1024 * 1024
_CHUNK_BYTES = 1024 * 1024
# Kısaltmalar satır içi görsellerden gelir; qpdf ikisini de çözer.
_FLATE = (Name.FlateDecode, Name.Fl)
_ASCII85 = (Name.ASCII85Decode, Name.A85)
_ASCII_HEX = (Name.ASCIIHexDecode, Name.AHx)
_SIMPLE_FILTERS = (*_FLATE, *_ASCII85, *_ASCII_HEX)
_LZW = (Name.LZWDecode, Name.LZW)
_RUN_LENGTH = (Name.RunLengthDecode, Name.RL)
_DCT = (Name.DCTDecode, Name.DCT)
# Bir katmanın verisini en çok kaç kat büyütebileceği.
_FLATE_RATIO = 1032
_ASCII85_RATIO = 4
_LZW_RATIO = 4096
_RUN_LENGTH_RATIO = 64
_ASCII85_END = b"~>"
_ASCII_HEX_END = b">"
# Kare boyutunu taşıyan JPEG işaretleri (SOF0-SOF15).
_JPEG_FRAME_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
# Uzunluk alanı taşımayan işaretler (SOI, TEM, RST0-RST7).
_JPEG_BARE_MARKERS = frozenset({0x01, 0xD8, *range(0xD0, 0xD8)})
_LZW_CLEAR = 256
_LZW_END = 257
_LZW_MIN_WIDTH = 9
# Tablo bu boylara ulaşınca kodlar bir bit genişler.
_LZW_WIDENING_SIZES = frozenset({511, 1023, 2047})
_RUN_LENGTH_END = 128
_STREAM_ERRORS = (
    pikepdf.PdfError,
    AttributeError,
    TypeError,
    ValueError,
)


def exceeds_decode_limits(pdf: pikepdf.Pdf) -> bool:
    """Bir akış veya bir sayfanın içeriği sınırdan büyük açılıyorsa True.
    Okunamayan akış sayılmaz; onu diğer denetimler ele alır."""
    for item in pdf.objects:
        if not isinstance(item, Stream):
            continue

        limit = (
            MAX_CONTENT_BYTES
            if item.get("/Subtype") == Name.Form
            else MAX_STREAM_BYTES
        )

        if _size_bound(item, limit) > limit and decoded_size(item, limit) > limit:
            return True

    return any(_exceeds_content_limit(page) for page in pdf.pages)


def _exceeds_content_limit(page: pikepdf.Page) -> bool:
    contents = page.obj.get("/Contents")

    if isinstance(contents, Stream):
        streams = [contents]
    elif isinstance(contents, pikepdf.Array):
        streams = [item for item in contents if isinstance(item, Stream)]
    else:
        return False

    bound = sum(_size_bound(item, MAX_CONTENT_BYTES) for item in streams)

    if bound <= MAX_CONTENT_BYTES:
        return False

    total = 0

    for item in streams:
        total += decoded_size(item, MAX_CONTENT_BYTES)

        if total > MAX_CONTENT_BYTES:
            return True

    return False


def _filters(stream) -> list:
    value = stream.get("/Filter")

    if value is None:
        return []

    return list(value) if isinstance(value, pikepdf.Array) else [value]


def _size_bound(stream, limit: int) -> int:
    """Açmadan bilinen üst sınır; JPEG için `limit` aşılmış sayılır."""
    try:
        bound = int(stream.get("/Length", 0))

        for name in _filters(stream):
            if name in _DCT:
                return limit + 1

            if name in _FLATE:
                bound *= _FLATE_RATIO
            elif name in _ASCII85:
                bound *= _ASCII85_RATIO
            elif name in _LZW:
                bound *= _LZW_RATIO
            elif name in _RUN_LENGTH:
                bound *= _RUN_LENGTH_RATIO

        return bound
    except _STREAM_ERRORS:
        return limit + 1


def decoded_size(stream, limit: int) -> int:
    """Açık boyut; `limit` aşılınca açmayı bırakır. Son Flate katmanı
    yalnızca sayılır, bellekte tutulmaz."""
    try:
        data = stream.read_raw_bytes()
        filters = _filters(stream)

        for index, name in enumerate(filters):
            if name in _FLATE and index == len(filters) - 1:
                return _inflated_size(data, limit)

            if name in _SIMPLE_FILTERS:
                data = _opened(name, data, limit)
            elif name in _LZW or name in _RUN_LENGTH:
                # Üstüne başka katman binen akış açılmadan ölçülemez.
                if index < len(filters) - 1:
                    return limit + 1

                if name in _RUN_LENGTH:
                    return _run_length_size(data)

                parameters = single_item(stream.get("/DecodeParms"))
                early = 1 if parameters is None else parameters.get("/EarlyChange", 1)

                return _lzw_size(data, int(early), limit)
            elif name in _DCT:
                return _jpeg_size(data)
            else:
                break

            if len(data) > limit:
                break

        return len(data)
    except _STREAM_ERRORS:
        return 0


def last_filter_input(stream, limit: int) -> bytes:
    """Son süzgece giren veri. Önündeki katmanlar en çok `limit` bayta kadar
    açılır; açılamayan katmanda boş döner."""
    data = stream.read_raw_bytes()

    for name in _filters(stream)[:-1]:
        if name not in _SIMPLE_FILTERS:
            return b""

        data = _opened(name, data, limit)

    return bytes(data)


def _opened(name: Name, data: bytes, limit: int) -> bytes | bytearray:
    if name in _FLATE:
        return _inflate(data, limit)

    if name in _ASCII85:
        return base64.a85decode(data.split(_ASCII85_END)[0])

    digits = b"".join(data.split(_ASCII_HEX_END)[0].split())

    return bytes.fromhex(digits.decode("ascii"))


def _inflated_chunks(raw: bytes) -> Iterator[bytes]:
    """Bozuk akışta o ana kadar açılan verilir: qpdf de oraya kadar
    açar."""
    inflater = zlib.decompressobj()

    try:
        while chunk := inflater.decompress(raw, _CHUNK_BYTES):
            yield chunk
            raw = inflater.unconsumed_tail
    except zlib.error:
        return


def _inflate(raw: bytes, limit: int) -> bytearray:
    data = bytearray()

    for chunk in _inflated_chunks(raw):
        data += chunk

        if len(data) > limit:
            break

    return data


def _inflated_size(raw: bytes, limit: int) -> int:
    size = 0

    for chunk in _inflated_chunks(raw):
        size += len(chunk)

        if size > limit:
            break

    return size


def _run_length_size(data: bytes) -> int:
    index = size = 0

    while index < len(data) and data[index] != _RUN_LENGTH_END:
        if data[index] < _RUN_LENGTH_END:
            count = data[index] + 1
            index += 1 + count
        else:
            count = 257 - data[index]
            index += 2

        size += count

    return size


def _lzw_size(data: bytes, early: int, limit: int) -> int:
    """Veriyi üretmeden, yalnızca tablodaki dizilerin boyunu izler."""
    literals = [1] * (_LZW_END + 1)
    lengths = list(literals)
    width = _LZW_MIN_WIDTH
    size = previous = buffer = bits = 0

    for byte in data:
        buffer = (buffer << 8 | byte) & 0xFFFFFF
        bits += 8

        if bits < width:
            continue

        bits -= width
        code = (buffer >> bits) & ((1 << width) - 1)

        if code == _LZW_CLEAR:
            lengths, width, previous = list(literals), _LZW_MIN_WIDTH, 0
            continue

        if code == _LZW_END:
            break

        if previous:
            lengths.append(previous + 1)

            if len(lengths) - 1 + early in _LZW_WIDENING_SIZES:
                width += 1

        if code >= len(lengths):
            break

        previous = lengths[code]
        size += previous

        if size > limit:
            break

    return size


def _jpeg_size(data: bytes) -> int:
    """Başlıktaki kare boyutu; sözlükteki Width/Height yanıltabilir."""
    index = 0

    while index + 9 < len(data) and data[index] == 0xFF:
        marker = data[index + 1]

        if marker == 0xFF:
            index += 1
        elif marker in _JPEG_BARE_MARKERS:
            index += 2
        elif marker in _JPEG_FRAME_MARKERS:
            height = int.from_bytes(data[index + 5 : index + 7], "big")
            width = int.from_bytes(data[index + 7 : index + 9], "big")

            return width * height * data[index + 9]
        else:
            index += 2 + int.from_bytes(data[index + 2 : index + 4], "big")

    return 0
