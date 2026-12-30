"""Satır içi görselin nerede bittiği (ISO 32000-1, 8.9.7)."""

import zlib

import pytest

from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.instructions import read_instructions
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams

GRAY = b"/W 4 /H 1 /BPC 8 /CS /G"
FAKE_END = b"ab EI (X) Tj ET %"
PACKED = zlib.compress(b"\x00" * 100)


def is_verified(entries, data):
    """`EI` yerinin doğrulanıp doğrulanmadığı."""
    found = []
    content = b"BI " + entries + b" ID " + data + b" EI Q"
    read_instructions(
        ContentStreams([content]),
        found.append,
        ContentBudget(ContentLimits(), lambda: None),
    )
    [image] = [item for item in found if item.operator == "BI"]

    return image.operands is not None


@pytest.mark.parametrize(
    ("entries", "data"),
    [
        (GRAY, b"abcd"),
        (GRAY, b"a\n\x00 "),
        (GRAY, b"abcd\r\n"),
        (b"/Width 4 /Height 1 /BitsPerComponent 8 /ColorSpace /DeviceGray",
         b"abcd"),
        (b"/W 2 /H 2 /BPC 8 /CS /RGB", b"a" * 12),
        (b"/W 1 /H 2 /BPC 8 /CS /CMYK", b"a" * 8),
        (b"/W 3 /H 2 /BPC 4 /CS [/I /RGB 1 <000000FFFFFF>]", b"abcd"),
        # Her satır tam bayta tamamlanır.
        (b"/W 9 /H 2 /IM true", b"abcd"),
        (GRAY + b" /F /Fl", PACKED),
        (GRAY + b" /F [/FlateDecode /DCT]", PACKED + b"\n"),
        (GRAY + b" /F /AHx", b"00 11 22 33>"),
        (GRAY + b" /Filter /A85", b"zzz~>"),
    ],
    ids=[
        "gray",
        "whitespace data",
        "line end",
        "long names",
        "rgb",
        "cmyk",
        "indexed",
        "mask",
        "flate",
        "filter list",
        "hexadecimal",
        "base 85",
    ],
)
def test_whole_image_is_verified(entries, data):
    assert is_verified(entries, data)


@pytest.mark.parametrize(
    ("entries", "data"),
    [
        (b"/W 17 /H 1 /BPC 8 /CS /G", FAKE_END),
        (GRAY, b"abcde"),
        (GRAY, b"ab"),
        (b"/W 4 /H 1 /BPC 8", b"abcd"),
        (b"/W 4 /H 1 /BPC 8 /CS /Named", b"abcd"),
        (b"/W -4 /H -1 /BPC 8 /CS /G", b"abcd"),
        (b"/W 9 " + GRAY, b"abcd"),
        (b"/Width 9 " + GRAY, b"abcd"),
        (GRAY + b" /F", b"abcd"),
        (b"/W\xff 4 /H 1 /BPC 8 /CS /G", b"abcd"),
        (GRAY + b" /F /Fl", PACKED[:-6]),
        (GRAY + b" /F /Fl", PACKED + b"x"),
        (GRAY + b" /F /Fl", b"abcd"),
        (GRAY + b" /F /AHx", b"00 11"),
        (GRAY + b" /F /AHx", b"00>11>"),
        # Bu süzgeçlerin sonu, veri çözülmeden bilinmez.
        (GRAY + b" /F /DCT", b"\xff\xd8\xff\xd9"),
        (GRAY + b" /F /CCF", b"abcd"),
    ],
    ids=[
        "end inside the data",
        "too long",
        "too short",
        "no color space",
        "named color space",
        "negative size",
        "repeated key",
        "key repeated in its long form",
        "key without a value",
        "unreadable key",
        "unfinished flate",
        "data after flate",
        "not flate",
        "no end mark",
        "data after the end mark",
        "jpeg",
        "fax",
    ],
)
def test_uncertain_end_is_not_accepted(entries, data):
    assert not is_verified(entries, data)
