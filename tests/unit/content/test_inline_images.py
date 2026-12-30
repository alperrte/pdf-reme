"""Satır içi görselin nerede bittiği (ISO 32000-1, 8.9.7)."""

import random
import tracemalloc
import zlib

import pytest

from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimitError,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.instructions import read_instructions
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams

GRAY = b"/W 4 /H 1 /BPC 8 /CS /G"
FAKE_END = b"ab EI (X) Tj ET %"
PACKED = zlib.compress(b"\x00" * 100)
MEBIBYTE = 1024 * 1024


class Cancelled(Exception):
    pass


def read(content, check=lambda: None, **limits):
    found = []
    read_instructions(
        ContentStreams([content]),
        found.append,
        ContentBudget(ContentLimits(**limits), check),
    )

    return found


def flate_image(data):
    return b"BI " + GRAY + b" /F /Fl ID " + data + b" EI\n"


def is_verified(entries, data):
    """`EI` yerinin doğrulanıp doğrulanmadığı."""
    found = read(b"BI " + entries + b" ID " + data + b" EI Q")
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
        (GRAY + b" /L 4", b"abcd\n"),
        (GRAY + b" /F /Fl /Length %d" % len(PACKED), PACKED),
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
        "declared length",
        "declared length of flate",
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
        (GRAY + b" /L 9", b"abcd"),
        (GRAY + b" /L 3", b"abcd"),
        (GRAY + b" /L /Four", b"abcd"),
        (GRAY + b" /F /Fl /Length 9", PACKED),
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
        "declared longer",
        "declared shorter",
        "declared as a name",
        "flate declared shorter",
        "jpeg",
        "fax",
    ],
)
def test_uncertain_end_is_not_accepted(entries, data):
    assert not is_verified(entries, data)


@pytest.mark.parametrize(
    ("end", "is_whole"),
    [(b"", True), (b"\n" * MEBIBYTE, True), (b"\n" * MEBIBYTE + b"x", False)],
    ids=["nothing", "line ends", "something else"],
)
def test_data_larger_than_a_chunk_is_verified(end, is_whole):
    data = random.Random(0).randbytes(300_000)

    assert is_verified(GRAY + b" /F /Fl", zlib.compress(data) + end) is is_whole


def test_images_of_a_page_share_one_limit():
    image = flate_image(zlib.compress(bytes(1000)))

    assert len(read(image * 3, inline_image_bytes=3000)) == 3

    with pytest.raises(ContentLimitError):
        read(image * 3, inline_image_bytes=2999)


def test_unfinished_image_is_counted_too():
    image = flate_image(zlib.compress(bytes(1000))[:-4])

    with pytest.raises(ContentLimitError):
        read(image * 3, inline_image_bytes=2999)


def test_opened_image_is_neither_kept_nor_read_past_the_limit():
    """1000 kat sıkışmış 32 MiB."""
    content = flate_image(zlib.compress(bytes(32 * MEBIBYTE), 9))
    calls = 0

    def check():
        nonlocal calls
        calls += 1

    tracemalloc.start()

    try:
        with pytest.raises(ContentLimitError):
            read(content, check, inline_image_bytes=16 * MEBIBYTE)

        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak < MEBIBYTE
    # İptal, açılan her 64 KiB'de bir yoklandı.
    assert 256 <= calls < 300


@pytest.mark.parametrize(
    "data",
    [
        zlib.compress(bytes(4 * MEBIBYTE), 9),
        # Hiç çıktı vermeyen boş bloklar.
        b"\x78\x01" + b"\x00\x00\x00\xff\xff" * 100_000,
    ],
    ids=["large output", "no output"],
)
def test_image_being_opened_can_be_cancelled(data):
    calls = 0

    def cancel():
        nonlocal calls
        calls += 1

        if calls > 3:
            raise Cancelled

    with pytest.raises(Cancelled):
        read(flate_image(data), cancel)

    assert calls == 4
