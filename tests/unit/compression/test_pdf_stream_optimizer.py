import random
import zlib

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, Pdf, Stream

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.infrastructure.pdf import pdf_stream_optimizer
from pdf_reme.infrastructure.pdf.pdf_analysis_service import (
    PdfAnalysisService,
)
from pdf_reme.infrastructure.pdf.pdf_stream_optimizer import (
    estimate_saving,
    recompress_streams,
)

WIDTH, HEIGHT = 120, 80
TEXT = b"BT /F1 12 Tf 40 700 Td (Tekrarlayan satir) Tj ET\n" * 200


def _gradient(components):
    return bytes(
        (x + y * 2 + channel * 40) % 256
        for y in range(HEIGHT)
        for x in range(WIDTH)
        for channel in range(components)
    )


def _flate(pdf, data, raw=None, level=1, **entries):
    stream = Stream(pdf, b"")
    stream.write(
        zlib.compress(data, level) if raw is None else raw,
        filter=Name.FlateDecode,
    )

    for key, value in entries.items():
        stream[Name("/" + key)] = value

    return stream


def _image(pdf, data, **entries):
    return _flate(
        pdf,
        data,
        Type=Name.XObject,
        Subtype=Name.Image,
        Width=WIDTH,
        Height=HEIGHT,
        BitsPerComponent=8,
        **entries,
    )


def _run(pdf, cache=None, token=None, progress=None):
    recompress_streams(
        pdf,
        {} if cache is None else cache,
        token or CancellationToken(),
        progress,
    )


@pytest.mark.parametrize("parameters", [None, Dictionary(Predictor=1)])
def test_filter_in_an_array_does_not_grow_on_save(tmp_path, parameters):
    """qpdf, filtresi dizide duran akışı kendi seviyesiyle yeniden yazar."""
    words = [b"%d Tj " % (number**3) for number in range(300)]
    data = b"".join(random.Random(1).choices(words, k=20_000))
    pdf = Pdf.new()
    stream = _flate(pdf, data, level=9)
    size = len(stream.read_raw_bytes())
    stream.Filter = Array([Name.FlateDecode])
    stream.DecodeParms = Array([parameters])
    pdf.Root.Data = pdf.make_indirect(stream)

    _run(pdf)
    pdf.save(tmp_path / "saved.pdf")

    with pikepdf.open(tmp_path / "saved.pdf") as saved:
        assert saved.Root.Data.read_bytes() == data
        assert len(saved.Root.Data.read_raw_bytes()) <= size
        assert saved.Root.Data.get("/DecodeParms") == parameters


def test_flate_stream_shrinks_without_changing_content():
    pdf = Pdf.new()
    stream = _flate(pdf, TEXT)
    before = len(stream.read_raw_bytes())

    _run(pdf)

    assert len(stream.read_raw_bytes()) < before
    assert stream.read_bytes() == TEXT
    assert stream.Filter == Name.FlateDecode
    assert "/DecodeParms" not in stream


def test_single_filter_array_and_parameters_are_kept():
    pdf = Pdf.new()
    rows = b"".join(b"\x02" + bytes(WIDTH) for _ in range(HEIGHT))
    stream = Stream(pdf, b"")
    stream.write(
        zlib.compress(rows, 1),
        filter=Array([Name.FlateDecode]),
        decode_parms=Array([Dictionary(Predictor=12, Columns=WIDTH)]),
    )
    decoded = stream.read_bytes()
    before = len(stream.read_raw_bytes())

    _run(pdf)

    assert len(stream.read_raw_bytes()) < before
    assert zlib.decompress(stream.read_raw_bytes()) == rows
    assert stream.read_bytes() == decoded


@pytest.mark.parametrize(
    ("components", "color_space"),
    [(1, Name.DeviceGray), (3, Name.DeviceRGB)],
)
def test_eight_bit_image_gets_png_predictor(components, color_space):
    pdf = Pdf.new()
    pixels = _gradient(components)
    image = _image(pdf, pixels, ColorSpace=color_space)

    _run(pdf)

    parameters = image.DecodeParms
    assert (
        int(parameters.Predictor),
        int(parameters.Colors),
        int(parameters.BitsPerComponent),
        int(parameters.Columns),
    ) == (15, components, 8, WIDTH)
    assert image.read_bytes() == pixels
    assert len(image.read_raw_bytes()) < len(zlib.compress(pixels, 9))


@pytest.mark.parametrize(
    "entries",
    [
        {"BitsPerComponent": 16},
        {"Width": WIDTH * 3 // 2},
        {"Width": 0},
        {"Width": Name.Bozuk},
        {"DecodeParms": Dictionary(Predictor=2, Colors=3, Columns=WIDTH)},
    ],
    ids=["16_bit", "two_components", "zero_width", "name_width", "tiff"],
)
def test_predictor_is_not_added_to_other_layouts(entries):
    pdf = Pdf.new()
    image = _image(pdf, _gradient(3))

    for key, value in entries.items():
        image[Name("/" + key)] = value

    parameters = repr(image.get("/DecodeParms"))

    _run(pdf)

    assert repr(image.get("/DecodeParms")) == parameters
    assert zlib.decompress(image.read_raw_bytes()) == _gradient(3)


def test_too_wide_image_gets_no_predictor():
    pdf = Pdf.new()
    width = (1 << 16) + 1
    image = _image(pdf, bytes(width))
    image.Width, image.Height = width, 1

    _run(pdf)

    assert "/DecodeParms" not in image


def test_stream_is_left_alone_when_it_would_not_shrink():
    pdf = Pdf.new()
    data = random.Random(7).randbytes(4000)
    stream = _flate(pdf, data, level=9)
    raw = stream.read_raw_bytes()
    cache = {}

    _run(pdf, cache)

    assert stream.read_raw_bytes() == raw
    assert cache == {stream.objgen: None}


@pytest.mark.parametrize(
    "raw",
    [
        zlib.compress(TEXT, 1)[:-6],
        zlib.compress(TEXT, 1) + b"\n",
        b"zlib degil",
        b"",
    ],
    ids=["truncated", "trailing_byte", "garbage", "empty"],
)
def test_broken_or_trailing_data_is_left_untouched(raw):
    pdf = Pdf.new()
    stream = _flate(pdf, TEXT, raw=raw)

    _run(pdf)

    assert stream.read_raw_bytes() == raw


def test_stream_over_the_decode_limit_is_left_untouched(monkeypatch):
    monkeypatch.setattr(
        pdf_stream_optimizer,
        "MAX_DECODED_BYTES",
        len(TEXT) - 1,
    )
    pdf = Pdf.new()
    bomb = _flate(pdf, TEXT)
    small = _flate(pdf, TEXT[:-1])
    raw = bomb.read_raw_bytes()
    small_before = len(small.read_raw_bytes())

    _run(pdf)

    assert bomb.read_raw_bytes() == raw
    assert len(small.read_raw_bytes()) < small_before


def test_bytes_waiting_for_compression_are_bounded(monkeypatch):
    monkeypatch.setattr(
        pdf_stream_optimizer,
        "MAX_DECODED_BYTES",
        len(TEXT),
    )
    pdf = Pdf.new()
    streams = [_flate(pdf, TEXT) for _ in range(12)]

    _run(pdf)

    for stream in streams:
        assert stream.read_bytes() == TEXT
        assert len(stream.read_raw_bytes()) < len(zlib.compress(TEXT, 1))


@pytest.mark.parametrize(
    "kind",
    ["metadata", "object_stream", "external", "chain", "other_filter"],
)
def test_protected_streams_are_not_touched(kind):
    pdf = Pdf.new()
    stream = _flate(pdf, TEXT)

    if kind == "metadata":
        stream.Type = Name.Metadata
    elif kind == "object_stream":
        stream.Type = Name.ObjStm
    elif kind == "external":
        stream.F = pikepdf.String("dis.bin")
    elif kind == "chain":
        stream.write(
            zlib.compress(zlib.compress(TEXT, 1), 1),
            filter=Array([Name.FlateDecode, Name.FlateDecode]),
        )
    else:
        stream.write(TEXT, filter=Name.RunLengthDecode)

    raw = stream.read_raw_bytes()

    _run(pdf)

    assert stream.read_raw_bytes() == raw


def test_cached_result_is_reused_without_compressing_again(
    tmp_path,
    monkeypatch,
):
    source = tmp_path / "source.pdf"
    pdf = Pdf.new()
    pdf.add_blank_page()
    pdf.pages[0].obj.Contents = _flate(pdf, TEXT)
    pdf.pages[0].obj.Resources = Dictionary(
        XObject=Dictionary(
            Im1=_image(pdf, _gradient(3), ColorSpace=Name.DeviceRGB),
        ),
    )
    pdf.save(source, compress_streams=False)
    cache = {}

    with pikepdf.open(source) as first:
        _run(first, cache)
        expected = [
            item.read_raw_bytes()
            for item in first.objects
            if isinstance(item, Stream)
        ]

    def fail(*_):
        raise AssertionError("yeniden hesaplandı")

    monkeypatch.setattr(pdf_stream_optimizer, "_encode", fail)

    with pikepdf.open(source) as second:
        _run(second, cache)
        actual = [
            item.read_raw_bytes()
            for item in second.objects
            if isinstance(item, Stream)
        ]

    assert cache
    assert actual == expected


def test_cancellation_stops_between_streams():
    pdf = Pdf.new()

    for _ in range(6):
        _flate(pdf, TEXT)

    token = CancellationToken()

    def cancel(fraction):
        if fraction > 0:
            token.cancel()

    with pytest.raises(CompressionCancelled):
        _run(pdf, token=token, progress=cancel)


def test_progress_is_reported_per_stream():
    pdf = Pdf.new()

    for _ in range(4):
        _flate(pdf, TEXT)

    fractions = []

    _run(pdf, progress=fractions.append)

    assert fractions == [0, 0.25, 0.5, 0.75]


def _lines(count):
    randomizer = random.Random(11)

    return b"".join(
        b"q %d 0 0 %d %d %d cm /Im%d Do Q\n"
        % tuple(randomizer.randrange(500) for _ in range(5))
        for _ in range(count)
    )


def _saving(*streams):
    return estimate_saving(list(streams), CancellationToken())


def _actual_saving(stream):
    raw = stream.read_raw_bytes()

    return len(raw) - len(zlib.compress(zlib.decompress(raw), 9))


@pytest.mark.parametrize("count", [200, 20_000], ids=["whole", "middle"])
def test_saving_estimate_follows_the_real_gain(count):
    pdf = Pdf.new()
    stream = _flate(pdf, _lines(count))

    assert _saving(stream) == pytest.approx(_actual_saving(stream), rel=0.25)


def test_saving_estimate_counts_the_image_predictor():
    pdf = Pdf.new()
    image = _image(pdf, _gradient(3), ColorSpace=Name.DeviceRGB)
    raw_size = len(image.read_raw_bytes())
    saving = _saving(image)

    _run(pdf)

    assert saving > raw_size / 2
    assert saving == pytest.approx(
        raw_size - len(image.read_raw_bytes()),
        rel=0.3,
    )


@pytest.mark.parametrize(
    "raw",
    [
        zlib.compress(TEXT, 9),
        zlib.compress(TEXT, 1) + b"\n",
        zlib.compress(b""),
        b"zlib degil",
    ],
    ids=["already_small", "trailing_newline", "empty", "garbage"],
)
def test_saving_estimate_is_zero_without_possible_gain(raw):
    pdf = Pdf.new()

    assert _saving(_flate(pdf, TEXT, raw=raw)) == 0


def test_unsampled_streams_follow_the_sampled_ratio(monkeypatch):
    pdf = Pdf.new()
    streams = [_flate(pdf, _lines(300)) for _ in range(4)]
    expected = _saving(*streams)
    monkeypatch.setattr(pdf_stream_optimizer, "_SAMPLE_BUDGET_BYTES", 1)

    assert _saving(*streams) == pytest.approx(expected, rel=0.05)


def test_saving_estimate_does_not_skip_past_the_limit(monkeypatch):
    pdf = Pdf.new()
    stream = _flate(pdf, bytes(4 * 1024 * 1024), level=9)
    monkeypatch.setattr(pdf_stream_optimizer, "MAX_DECODED_BYTES", 1024)

    assert _saving(stream, stream) == 0


def test_saving_estimate_is_cancellable():
    pdf = Pdf.new()
    token = CancellationToken()
    token.cancel()

    with pytest.raises(CompressionCancelled):
        estimate_saving([_flate(pdf, TEXT)], token)


def test_analysis_reports_the_saving_of_referenced_streams_only(tmp_path):
    source = tmp_path / "source.pdf"
    pdf = Pdf.new()
    pdf.add_blank_page()
    content = _lines(2000)
    pdf.pages[0].obj.Contents = _flate(pdf, content)
    pdf.save(source, compress_streams=False)

    analysis = PdfAnalysisService().analyze(source)

    assert 0 < analysis.flate_saving_bytes < len(content)

    with pikepdf.open(source) as saved:
        saved.pages[0].obj.Contents.write(b"")
        _flate(saved, content)
        orphan = tmp_path / "orphan.pdf"
        saved.save(orphan, compress_streams=False)

    assert PdfAnalysisService().analyze(orphan).flate_saving_bytes == 0
