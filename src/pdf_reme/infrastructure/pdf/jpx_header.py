"""JPEG 2000 verisinin başlığı; görsel çözülmeden okunur."""

import re

_CODESTREAM = b"\xff\x4f\xff\x51"
# Kod akışının başı (SOC, SIZ) ile bileşen sayısı arasında SIZ'in uzunluk,
# yetenek ve sekiz ölçü alanı vardır. Ardından ilk bileşenin derinliği gelir.
_SIZES = re.compile(_CODESTREAM + rb".{36}(..)(.)", re.DOTALL)
# Derinlik baytının en üst biti işaret bilgisidir; kalanı bit sayısının bir
# eksiğidir.
_DEPTH_BITS = 0x7F
_BOX_HEADER = 8
_BOX_LENGTH = 4
_CHANNEL_BYTES = 4


def component_count(data: bytes) -> int:
    """Görselin çözülünce vereceği bileşen sayısı; okunamıyorsa 0."""
    counts = [int.from_bytes(found[1]) for found in _SIZES.finditer(data)]

    if not counts:
        return 0

    header = data[: data.find(_CODESTREAM)]
    channels = header.find(b"cmap")

    # Paletli görselde bileşenleri palet verir.
    if b"pclr" in header and channels >= _BOX_LENGTH:
        size = int.from_bytes(header[channels - _BOX_LENGTH : channels])

        return (size - _BOX_HEADER) // _CHANNEL_BYTES

    return min(counts)


def sample_bits(data: bytes) -> int:
    """İlk bileşenin bit derinliği; okunamıyorsa 0."""
    found = _SIZES.search(data)

    return (found[2][0] & _DEPTH_BITS) + 1 if found else 0
