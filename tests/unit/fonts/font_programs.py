"""Elle kurulan en küçük CFF ve Type 1 programları."""

_CHARSTRING_KEY, _EEXEC_KEY = 4330, 55665
_CFF_HEADER = bytes([1, 0, 4, 4])


def number(value):
    """İki baytlık sayı; Type 2 ve DICT'te ortak."""
    return b"\x1c" + value.to_bytes(2, signed=True)


def offset(value):
    return b"\x1d" + value.to_bytes(4)


def index(*items):
    if not items:
        return b"\0\0"

    ends, position = [1], 1

    for item in items:
        position += len(item)
        ends.append(position)

    return b"".join(
        [
            len(items).to_bytes(2),
            b"\x04",
            *(end.to_bytes(4) for end in ends),
            *items,
        ]
    )


def cff(glyphs, *, encoding=None, cids=None, before_drawing=b""):
    """`glyphs`: ad → (genişlik, çiziyor mu). `cids` verilirse CID fontudur."""
    glyphs = {".notdef": (500, True), **glyphs}
    programs = index(
        *(
            number(width)
            + number(0)
            + b"\x16"
            + before_drawing
            + (number(100) + b"\x06" if draws else b"")
            + b"\x0e"
            for width, draws in glyphs.values()
        )
    )
    # Standart 391 addan sonra belgenin kendi adları gelir.
    strings = [b"Adobe", b"Identity"] if cids else [
        name.encode() for name in list(glyphs)[1:]
    ]
    ids = cids or range(391, 391 + len(glyphs) - 1)
    charset = b"\0" + b"".join(item.to_bytes(2) for item in ids)
    table = bytes([0, len(glyphs) - 1, *(encoding or ())])
    # nominalWidthX = 0; bütün genişlikler harf programında yazılıdır.
    private = number(0) + b"\x15"
    parts = [charset, table, programs, private]

    def top(start):
        places = []

        for part in parts:
            places.append(start)
            start += len(part)

        entries = offset(places[0]) + b"\x0f"
        entries += offset(places[2]) + b"\x11"

        if cids is None:
            entries += offset(places[1]) + b"\x10" if encoding else b""
            entries += offset(len(private)) + offset(places[3]) + b"\x12"
        else:
            entries = number(391) + number(392) + number(0) + b"\x0c\x1e" + entries
            entries += offset(start) + b"\x0c\x24"
            entries += offset(start + len(fonts(0))) + b"\x0c\x25"

        return entries

    def fonts(place):
        return index(offset(len(private)) + offset(place) + b"\x12")

    def head(start):
        return (
            _CFF_HEADER
            + index(b"Test")
            + index(top(start))
            + index(*strings)
            + index()
        )

    start = len(head(0))
    data = head(start) + b"".join(parts)

    if cids:
        place = start + len(charset) + len(table) + len(programs)
        data += fonts(place) + b"\0" + bytes(len(glyphs))

    return data


def _encrypted(data, key):
    result = bytearray()

    for byte in b"\0\0\0\0" + data:
        cipher = byte ^ (key >> 8)
        key = ((cipher + key) * 52845 + 22719) & 0xFFFF
        result.append(cipher)

    return bytes(result)


def _type1_number(value):
    return b"\xff" + value.to_bytes(4, signed=True)


def type1(glyphs, *, encoding="StandardEncoding def", is_hex=False):
    programs = b""

    for name, (width, draws) in glyphs.items():
        code = _type1_number(0) + _type1_number(width) + b"\x0d"
        code += _type1_number(50) + b"\x06" if draws else b""
        code = _encrypted(code + b"\x0e", _CHARSTRING_KEY)
        programs += b"/%s %d RD %s ND\n" % (name.encode(), len(code), code)

    private = _encrypted(
        b"dup /Private 8 dict dup begin /lenIV 4 def\n"
        b"2 index /CharStrings %d dict dup begin\n%send" % (len(glyphs), programs),
        _EEXEC_KEY,
    )

    if is_hex:
        private = private.hex().encode()

    return (
        b"%%!PS-AdobeFont-1.0: Test\n/FontMatrix [0.001 0 0 0.001 0 0] readonly def\n"
        b"/Encoding %s\ncurrentfile eexec\n%s" % (encoding.encode(), private)
    )
