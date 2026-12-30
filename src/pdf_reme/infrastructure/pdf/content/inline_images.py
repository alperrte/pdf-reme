"""Satır içi görsel verisinin gerçekten bulunan `EI` ile bittiğinin
denetimi (ISO 32000-1, 8.9.7)."""

import zlib
from itertools import batched

from pikepdf import Array, Name

_FULL_NAMES = {
    "/W": "/Width",
    "/H": "/Height",
    "/BPC": "/BitsPerComponent",
    "/CS": "/ColorSpace",
    "/IM": "/ImageMask",
    "/F": "/Filter",
}
_COMPONENTS = {
    "/G": 1,
    "/DeviceGray": 1,
    "/RGB": 3,
    "/DeviceRGB": 3,
    "/CMYK": 4,
    "/DeviceCMYK": 4,
}
_INDEXED = (Name.I, Name.Indexed)
_FLATE = (Name.Fl, Name.FlateDecode)
# Verinin sonunu, içinde geçemeyen bir işaretle bildiren süzgeçler.
_END_MARKS = {
    "/AHx": b">",
    "/ASCIIHexDecode": b">",
    "/A85": b"~>",
    "/ASCII85Decode": b"~>",
}
_BITS_PER_BYTE = 8
_CHUNK_BYTES = 64 * 1024


def is_whole_image(entries: list[object], data: bytes) -> bool:
    """Görsel verisi rastgele baytlardır ve içinde `EI` geçebilir; o zaman
    kalan veri sayfanın komutları sanılır. Sonu doğrulanamayan veri için
    False. `entries`, `BI` ile `ID` arasındaki adlar ve değerlerdir."""
    try:
        parameters = _parameters(entries)
    except ValueError:
        return False

    filters = parameters.get("/Filter")

    if isinstance(filters, Array):
        # Dosyadaki baytlar ilk süzgecin girdisidir.
        filters = filters[0] if len(filters) else None

    if filters is None:
        size = _raw_size(parameters)

        return (
            size is not None
            and len(data) >= size
            and not data[size:].strip()
        )

    if filters in _FLATE:
        return _is_whole_flate(data)

    mark = _END_MARKS.get(_name(filters))

    if mark is None:
        return False

    _, found, rest = data.partition(mark)

    return bool(found) and not rest.strip()


def _parameters(entries: list[object]) -> dict[str, object]:
    """Aynı bilgiyi iki kez veren görselde hangisinin geçerli olduğu
    görüntüleyiciye kalır: ValueError."""
    parameters: dict[str, object] = {}

    for key, value in batched(entries, 2, strict=True):
        name = _name(key)
        name = _FULL_NAMES.get(name, name)

        if name in parameters:
            raise ValueError("Yinelenen görsel anahtarı.")

        parameters[name] = value

    return parameters


def _raw_size(parameters: dict[str, object]) -> int | None:
    """Süzgeçsiz verinin boyu; her satır tam bayta tamamlanır."""
    width, height = parameters.get("/Width"), parameters.get("/Height")
    bits = parameters.get("/BitsPerComponent")
    components = _components(parameters.get("/ColorSpace"))

    if parameters.get("/ImageMask") is True:
        bits = components = 1

    if not all(
        type(value) is int and value > 0
        for value in (width, height, bits, components)
    ):
        return None

    return -(-width * components * bits // _BITS_PER_BYTE) * height


def _components(space: object) -> int | None:
    if isinstance(space, Array):
        return 1 if len(space) and space[0] in _INDEXED else None

    return _COMPONENTS.get(_name(space))


def _name(value: object) -> str | None:
    try:
        return str(value) if isinstance(value, Name) else None
    except UnicodeDecodeError:
        return None


def _is_whole_flate(data: bytes) -> bool:
    decoder = zlib.decompressobj()
    pending = data

    try:
        # Küçük bir veri belleği dolduracak kadar açılabilir.
        while pending and not decoder.eof:
            decoder.decompress(pending, _CHUNK_BYTES)
            pending = decoder.unconsumed_tail
    except zlib.error:
        return False

    return decoder.eof and not decoder.unused_data.strip()
