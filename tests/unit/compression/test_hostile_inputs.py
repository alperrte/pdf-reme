"""Güvenilmez girdiler: her biri anlaşılır bir CompressionError veya
geçerli bir çıktıyla biter; kaynak değişmez, artık dosya kalmaz."""

import base64
import hashlib
import random
import tempfile
import zlib
from dataclasses import replace
from io import BytesIO

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, Stream, String
from PIL import Image

from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
    SourceRejectedError,
)
from pdf_reme.application.compression.options import CompressionProfile
from pdf_reme.application.compression.presets import get_preset_options
from pdf_reme.infrastructure.pdf import pdf_decode_limits
from pdf_reme.infrastructure.pdf.pdf_compression_pipeline import (
    PdfCompressionPipeline,
)

BALANCED = get_preset_options(CompressionProfile.BALANCED)
# Hedef ve raster izni, görüntüye çevirme yolunu da çalıştırır.
FORCED = replace(BALANCED, target_size_bytes=500, allow_raster_fallback=True)
CONTENT = b"BT /F1 12 Tf 20 700 Td (PDF-REME) Tj ET\n" * 20
# Testlerde gerçek sınırlar yerine küçükleri kullanılır.
STREAM_LIMIT = 2 * 1024 * 1024
CONTENT_LIMIT = 256 * 1024
# qpdf yazarken ASCII ve LZW katmanlarını Flate'e çevirmesin.
AS_WRITTEN = {
    "stream_decode_level": pikepdf.StreamDecodeLevel.none,
    "compress_streams": False,
}


@pytest.fixture(autouse=True)
def temp_root(tmp_path, monkeypatch):
    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))

    yield root

    assert list(root.iterdir()) == []


@pytest.fixture
def small_limits(monkeypatch):
    monkeypatch.setattr(pdf_decode_limits, "MAX_STREAM_BYTES", STREAM_LIMIT)
    monkeypatch.setattr(pdf_decode_limits, "MAX_CONTENT_BYTES", CONTENT_LIMIT)


def _jpeg(size=(300, 200), mode="RGB"):
    bands = len(mode)
    pixels = random.Random(23).randbytes(size[0] * size[1] * bands)
    buffer = BytesIO()
    Image.frombytes(mode, size, pixels).save(buffer, "JPEG", quality=95)

    return buffer.getvalue()


def _image(pdf, data, **entries):
    image = Stream(pdf, data)
    image.Type = Name.XObject
    image.Subtype = Name.Image
    image.Width = 300
    image.Height = 200
    image.ColorSpace = Name.DeviceRGB
    image.BitsPerComponent = 8
    image.Filter = Name.DCTDecode

    for key, value in entries.items():
        image[f"/{key}"] = value

    return pdf.make_indirect(image)


def _build(path, prepare=None, image=None, **save):
    """Metinli ve görselli tek sayfalık belge; `prepare` onu bozar."""
    with pikepdf.new() as pdf:
        page = pdf.add_blank_page()
        page.obj.Contents = pdf.make_stream(CONTENT)
        page.obj.Resources = Dictionary()

        if image is None:
            image = _image(pdf, _jpeg())
        else:
            image = image(pdf)

        page.obj.Resources.XObject = Dictionary(Im1=image)

        if prepare is not None:
            prepare(pdf)

        pdf.save(path, **save)

    return path


def _patched(path, old, new):
    data = path.read_bytes()
    assert old in data, old
    path.write_bytes(data.replace(old, new, 1))

    return path


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(source, options):
    """Sonuç: CompressionError nedeni veya çıktı yazıldıysa None."""
    output = source.parent / "output" / "output.pdf"
    before = _digest(source)

    try:
        outcome = PdfCompressionPipeline().compress(source, output, options)
    except CompressionError as error:
        assert str(error)
        assert not output.exists()
        reason = error.reason
    else:
        with pikepdf.open(output) as pdf:
            assert len(pdf.pages) == outcome.page_count

        assert list(output.parent.iterdir()) == [output]
        output.unlink()
        reason = None

    assert _digest(source) == before
    assert not output.parent.exists() or list(output.parent.iterdir()) == []

    return reason


def _check(source):
    """Analiz ve iki sıkıştırma yolu aynı kurala uyar."""
    try:
        PdfCompressionPipeline().analyze(source)
    except CompressionError as error:
        assert str(error)

    return [_run(source, options) for options in (BALANCED, FORCED)]


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"%PDF-1.7\n",
        random.Random(23).randbytes(4096),
        b"%PDF-1.7\n" + random.Random(24).randbytes(4096),
        b"%PDF-1.7\n%%EOF\n",
    ],
    ids=["empty", "header", "random", "random_after_header", "no_objects"],
)
def test_non_pdf_bytes_are_rejected_as_corrupt(tmp_path, data):
    source = tmp_path / "source.pdf"
    source.write_bytes(data)

    assert _check(source) == [CompressionErrorReason.SOURCE_CORRUPT] * 2


@pytest.mark.parametrize("share", [0.1, 0.5, 0.9])
def test_truncated_file_is_rejected(tmp_path, share):
    source = _build(tmp_path / "source.pdf")
    data = source.read_bytes()
    source.write_bytes(data[: int(len(data) * share)])

    assert _check(source) == [CompressionErrorReason.SOURCE_CORRUPT] * 2


def test_broken_cross_reference_offset_is_rejected(tmp_path):
    source = _build(tmp_path / "source.pdf")
    data = source.read_bytes()
    start = data.rindex(b"startxref") + len(b"startxref\n")
    source.write_bytes(data[:start] + b"7\n%%EOF\n")

    assert _check(source) == [CompressionErrorReason.SOURCE_CORRUPT] * 2


def _page_tree_cycle(pdf):
    pages = pdf.Root.Pages
    pages.Kids.append(pages)


def _outline_cycle(pdf):
    item = pdf.make_indirect(Dictionary(Title=String("döngü")))
    item.Next = item
    item.First = item
    pdf.Root.Outlines = pdf.make_indirect(
        Dictionary(Type=Name.Outlines, First=item, Last=item)
    )


def _form_cycle(pdf):
    form = pdf.make_stream(b"/Fm1 Do")
    form.Type = Name.XObject
    form.Subtype = Name.Form
    form.BBox = Array([0, 0, 10, 10])
    form.Resources = Dictionary(XObject=Dictionary(Fm1=form))
    page = pdf.pages[0].obj
    page.Resources.XObject.Fm1 = form
    page.Contents = pdf.make_stream(CONTENT + b"/Fm1 Do /Im1 Do")


def _dangling_references(pdf):
    missing = pdf.make_indirect(Dictionary())
    pdf.pages[0].obj.Resources.Font = Dictionary(F1=missing)
    pdf.Root.Lang = missing


def _deep_nesting(pdf):
    value = Array([])

    for _ in range(400):
        value = Array([value])

    pdf.Root.Extra = pdf.make_indirect(value)


def _huge_page(pdf):
    pdf.pages[0].obj.MediaBox = Array([0, 0, 10**9, 10**9])


def _empty_page_box(pdf):
    pdf.pages[0].obj.MediaBox = Array([0, 0, 0, 0])


@pytest.mark.parametrize(
    "prepare",
    [
        _page_tree_cycle,
        _outline_cycle,
        _form_cycle,
        _dangling_references,
        _deep_nesting,
        _huge_page,
        _empty_page_box,
    ],
    ids=lambda prepare: prepare.__name__.strip("_"),
)
def test_malformed_structure_ends_cleanly(tmp_path, prepare):
    _check(_build(tmp_path / "source.pdf", prepare))


def test_document_without_pages_is_rejected(tmp_path):
    source = tmp_path / "source.pdf"

    with pikepdf.new() as pdf:
        pdf.save(source)

    assert _check(source) == [CompressionErrorReason.SOURCE_CORRUPT] * 2


def test_missing_stream_length_ends_cleanly(tmp_path):
    source = _build(
        tmp_path / "source.pdf",
        compress_streams=False,
        static_id=True,
    )
    # Boşluk, xref konumlarını korur.
    length = f"/Length {len(CONTENT)}".encode()
    _patched(source, length, b" " * len(length))

    _check(source)


def test_duplicate_object_definitions_end_cleanly(tmp_path):
    source = _build(tmp_path / "source.pdf")
    data = source.read_bytes()
    start = data.index(b"1 0 obj")
    end = data.index(b"endobj", start) + len(b"endobj\n")
    xref = data.rindex(b"xref")
    source.write_bytes(data[:xref] + data[start:end] + data[xref:])

    _check(source)


@pytest.mark.parametrize(
    "image",
    [
        lambda pdf: _image(pdf, _jpeg()[:200]),
        lambda pdf: _image(pdf, b"\xff\xd8 bozuk"),
        lambda pdf: _image(pdf, b""),
        lambda pdf: _image(pdf, _jpeg(), Width=3000, Height=2),
        lambda pdf: _image(pdf, _jpeg(), Width=0, Height=-5),
        lambda pdf: _image(pdf, _jpeg(), Width=10**6, Height=10**6),
        lambda pdf: _image(pdf, _jpeg(), ColorSpace=Name.DeviceGray),
        lambda pdf: _image(pdf, _jpeg(mode="L")),
        lambda pdf: _image(pdf, _jpeg(), ColorSpace=Name.Yok),
        lambda pdf: _image(pdf, _jpeg(), ColorSpace=7),
        lambda pdf: _image(pdf, _jpeg(), BitsPerComponent=1),
        lambda pdf: _image(pdf, b"veri", Filter=Name.FlateDecode),
        lambda pdf: _image(pdf, b"veri", Filter=Name.Yok),
    ],
    ids=[
        "truncated_jpeg",
        "garbage_jpeg",
        "empty_data",
        "swapped_size",
        "negative_size",
        "huge_declared_size",
        "gray_declared_for_rgb",
        "rgb_declared_for_gray",
        "unknown_color_space",
        "numeric_color_space",
        "one_bit_jpeg",
        "broken_flate",
        "unknown_filter",
    ],
)
def test_malformed_image_ends_cleanly(tmp_path, image):
    _check(_build(tmp_path / "source.pdf", image=image))


def _huge_jpeg_header():
    data = bytearray(_jpeg(mode="L"))
    frame = data.index(b"\xff\xc0")
    # İşaret (2), uzunluk (2) ve duyarlık (1) sonrası: yükseklik, genişlik.
    data[frame + 5 : frame + 9] = b"\xff\xdc\xff\xdc"

    return bytes(data)


def _zeros(size):
    return zlib.compress(bytes(size), 9)


def _lzw_zeros(size):
    """LZW'nin en verimli hali: her kod bir öncekinden bir bayt uzun."""
    codes, produced = [], 0

    while produced < size:
        codes += [(256, 12 if codes else 9), (0, 9)]
        produced += 1

        for length, code in enumerate(range(258, 4094), start=2):
            width = 9 + (code >= 511) + (code >= 1023) + (code >= 2047)
            codes.append((code, width))
            produced += length

    codes.append((257, 12))
    bits = "".join(f"{code:0{width}b}" for code, width in codes)
    bits += "0" * (-len(bits) % 8)

    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def _run_length_zeros(size):
    return b"\x81\x00" * (size // 128 + 1) + b"\x80"


def _content(data, filters):
    def prepare(pdf):
        stream = Stream(pdf, b"")
        stream.write(data, filter=filters)
        pdf.pages[0].obj.Contents = stream

    return prepare


def _extra_stream(data, filters):
    def prepare(pdf):
        stream = Stream(pdf, b"")
        stream.write(data, filter=filters)
        pdf.Root.Extra = stream

    prepare.data = data

    return prepare


def _build_as_written(path, prepare):
    source = _build(path, prepare, **AS_WRITTEN)

    if hasattr(prepare, "data"):
        with pikepdf.open(source) as pdf:
            assert pdf.Root.Extra.read_raw_bytes() == prepare.data

    return source


def _bomb_form(pdf):
    form = Stream(pdf, b"")
    form.write(_zeros(CONTENT_LIMIT + 1), filter=Name.FlateDecode)
    form.Type = Name.XObject
    form.Subtype = Name.Form
    form.BBox = Array([0, 0, 10, 10])
    pdf.pages[0].obj.Resources.XObject.Fm1 = form


def _bomb_content(pdf):
    stream = Stream(pdf, b"")
    stream.write(_zeros(CONTENT_LIMIT + 1), filter=Name.FlateDecode)
    pdf.pages[0].obj.Contents = stream


def _split_content(pdf):
    pdf.pages[0].obj.Contents = Array(
        [pdf.make_stream(b" " * (CONTENT_LIMIT // 2 + 1)) for _ in range(2)]
    )


@pytest.mark.parametrize(
    "prepare",
    [
        _extra_stream(_zeros(STREAM_LIMIT + 1), Name.FlateDecode),
        _extra_stream(
            zlib.compress(_zeros(STREAM_LIMIT + 1)),
            Array([Name.FlateDecode, Name.FlateDecode]),
        ),
        _extra_stream(
            base64.a85encode(_zeros(STREAM_LIMIT + 1)) + b"~>",
            Array([Name.ASCII85Decode, Name.FlateDecode]),
        ),
        _extra_stream(
            _zeros(STREAM_LIMIT + 1).hex().encode() + b">",
            Array([Name.ASCIIHexDecode, Name.FlateDecode]),
        ),
        # Sonu bozuk akış da bozulduğu yere kadar açılır.
        _extra_stream(
            _zeros(2 * STREAM_LIMIT)[:-6] + b"bozuk!",
            Name.FlateDecode,
        ),
        _content(_lzw_zeros(CONTENT_LIMIT + 1), Name.LZWDecode),
        _content(_run_length_zeros(CONTENT_LIMIT + 1), Name.RunLengthDecode),
        # Alttaki katman ölçülemediği için ihtiyaten reddedilir.
        _content(
            _run_length_zeros(CONTENT_LIMIT + 1),
            Array([Name.RunLengthDecode, Name.FlateDecode]),
        ),
        _bomb_form,
        _bomb_content,
        _split_content,
    ],
    ids=[
        "flate",
        "double_flate",
        "ascii85_flate",
        "hex_flate",
        "corrupt_tail",
        "lzw_content",
        "run_length_content",
        "run_length_flate",
        "form_content",
        "page_content",
        "split_page_content",
    ],
)
def test_expansion_bomb_is_rejected(tmp_path, small_limits, prepare):
    source = _build_as_written(tmp_path / "source.pdf", prepare)

    assert _check(source) == [CompressionErrorReason.SOURCE_TOO_LARGE] * 2


@pytest.mark.parametrize(
    ("data", "filter_name"),
    [
        (_lzw_zeros(300_000), Name.LZWDecode),
        (_run_length_zeros(300_000), Name.RunLengthDecode),
    ],
    ids=["lzw", "run_length"],
)
def test_counted_size_matches_the_decoder(data, filter_name):
    """Boyut veri açılmadan sayılır; qpdf'in açtığıyla aynı olmalı."""
    with pikepdf.new() as pdf:
        stream = Stream(pdf, b"")
        stream.write(data, filter=filter_name)

        assert pdf_decode_limits._decoded_size(
            stream,
            pdf_decode_limits.MAX_STREAM_BYTES,
        ) == len(stream.read_bytes(pikepdf.StreamDecodeLevel.specialized))


def test_huge_jpeg_frame_is_rejected(tmp_path, small_limits):
    source = _build(
        tmp_path / "source.pdf",
        image=lambda pdf: _image(
            pdf,
            _huge_jpeg_header(),
            ColorSpace=Name.DeviceGray,
        ),
    )

    assert _check(source) == [CompressionErrorReason.SOURCE_TOO_LARGE] * 2


@pytest.mark.parametrize(
    "prepare",
    [
        _extra_stream(_zeros(STREAM_LIMIT), Name.FlateDecode),
        _extra_stream(
            base64.a85encode(zlib.compress(CONTENT)) + b"~>",
            Array([Name.ASCII85Decode, Name.FlateDecode]),
        ),
        _extra_stream(b"\x80\x0b\x60\x50\x22\x0c\x0c\x85\x01", Name.LZWDecode),
        _extra_stream(b"bozuk" * 1024, Name.FlateDecode),
    ],
    ids=["at_the_limit", "ascii85_flate", "lzw", "broken"],
)
def test_stream_within_the_limit_is_accepted(tmp_path, small_limits, prepare):
    source = _build_as_written(tmp_path / "source.pdf", prepare)

    with pikepdf.open(source) as pdf:
        assert not pdf_decode_limits.exceeds_decode_limits(pdf)


def test_real_limits_reject_a_small_file_that_expands_hugely(tmp_path):
    compressor = zlib.compressobj(9)
    block = bytes(1024 * 1024)
    data = b"".join(
        compressor.compress(block)
        for _ in range(pdf_decode_limits.MAX_STREAM_BYTES // len(block) + 1)
    )
    source = _build_as_written(
        tmp_path / "source.pdf",
        _extra_stream(data + compressor.flush(), Name.FlateDecode),
    )

    assert source.stat().st_size < 1024 * 1024

    with pytest.raises(SourceRejectedError) as error:
        PdfCompressionPipeline().analyze(source)

    assert error.value.reason == CompressionErrorReason.SOURCE_TOO_LARGE
