import random
import zlib
from io import BytesIO

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, Stream, String
from PIL import Image, ImageCms

from pdf_reme.application.pdf_analysis import (
    ImageEncoding,
    UnsupportedImageReason,
)
from pdf_reme.infrastructure.pdf.pdf_image_support import (
    inspect_image,
    inspect_soft_mask,
    read_image_source,
)

SIZE = (64, 48)
QUALITY_TOLERANCE = 2


@pytest.fixture
def pdf():
    # Akışlar, ait oldukları belge kapanınca geçersiz olur.
    with pikepdf.new() as document:
        yield document


def _jpeg(mode="RGB", size=SIZE, **save_options):
    save_options.setdefault("quality", 90)
    channels = len(Image.new(mode, (1, 1)).getbands())
    pixels = random.Random(7).randbytes(size[0] * size[1] * channels)
    output = BytesIO()
    Image.frombytes(mode, size, pixels).save(
        output,
        format="JPEG",
        **save_options,
    )

    return output.getvalue()


def _image(pdf, data=None, **entries):
    stream = Stream(pdf, data if data is not None else _jpeg())
    stream.Type = Name.XObject
    stream.Subtype = Name.Image
    stream.Width, stream.Height = SIZE
    stream.ColorSpace = Name.DeviceRGB
    stream.BitsPerComponent = 8
    stream.Filter = Name.DCTDecode

    for key, value in entries.items():
        stream[Name("/" + key)] = value

    return stream


def _icc_space(pdf, components, data_space):
    profile = ImageCms.ImageCmsProfile(
        ImageCms.createProfile("sRGB")
    ).tobytes()
    stream = pdf.make_stream(
        profile[:16] + data_space + profile[20:]
    )
    stream.N = components

    return Array([Name.ICCBased, stream])


def _cal_space(family):
    return Array(
        [family, Dictionary(WhitePoint=[0.9505, 1, 1.089])]
    )


def _separation_space(pdf):
    tint = pdf.make_stream(b"{0 0 0}")
    tint.FunctionType = 4
    tint.Domain = [0, 1]
    tint.Range = [0, 1] * 4

    return Array([Name.Separation, Name.Spot, Name.DeviceCMYK, tint])


def _samples(pdf, components=3, **entries):
    entries.setdefault("Filter", Name.FlateDecode)

    return _image(
        pdf,
        zlib.compress(bytes(SIZE[0] * SIZE[1] * components)),
        **entries,
    )


@pytest.mark.parametrize(
    ("mode", "components", "color_space"),
    [
        ("RGB", 3, lambda pdf: Name.DeviceRGB),
        ("L", 1, lambda pdf: Name.DeviceGray),
        ("RGB", 3, lambda pdf: _cal_space(Name.CalRGB)),
        ("L", 1, lambda pdf: _cal_space(Name.CalGray)),
        ("RGB", 3, lambda pdf: _icc_space(pdf, 3, b"RGB ")),
        ("L", 1, lambda pdf: _icc_space(pdf, 1, b"GRAY")),
        ("L", 1, _separation_space),
        ("CMYK", 4, lambda pdf: Name.DeviceCMYK),
        ("CMYK", 4, lambda pdf: _icc_space(pdf, 4, b"CMYK")),
    ],
    ids=[
        "device_rgb",
        "device_gray",
        "cal_rgb",
        "cal_gray",
        "icc_rgb",
        "icc_gray",
        "separation",
        "device_cmyk",
        "icc_cmyk",
    ],
)
def test_supported_color_space(pdf, mode, components, color_space):
    image = _image(pdf, _jpeg(mode), ColorSpace=color_space(pdf))

    support = inspect_image(image)

    assert support.unsupported_reason is None
    assert support.components == components
    assert support.jpeg_quality is not None


UNSUPPORTED = {
    "premultiplied_smask": (
        UnsupportedImageReason.MASK,
        {"SMask": lambda pdf: _image(pdf, Matte=Array([0, 0, 0]))},
    ),
    "smask_in_jpx_data": (
        UnsupportedImageReason.MASK,
        {"SMaskInData": lambda pdf: 1},
    ),
    "color_key_mask": (
        UnsupportedImageReason.MASK,
        {"Mask": lambda pdf: Array([0, 0, 0, 0, 0, 0])},
    ),
    "image_mask": (
        UnsupportedImageReason.MASK,
        {"ImageMask": lambda pdf: True},
    ),
    "one_bit": (
        UnsupportedImageReason.BITS_PER_COMPONENT,
        {"BitsPerComponent": lambda pdf: 1},
    ),
    "ccitt": (
        UnsupportedImageReason.FILTER,
        {"Filter": lambda pdf: Name.CCITTFaxDecode},
    ),
    "filter_chain": (
        UnsupportedImageReason.FILTER,
        {"Filter": lambda pdf: Array([Name.FlateDecode, Name.DCTDecode])},
    ),
    "cmyk_without_adobe_marker": (
        UnsupportedImageReason.JPEG_ENCODING,
        {"ColorSpace": lambda pdf: Name.DeviceCMYK},
    ),
    "device_n": (
        UnsupportedImageReason.COLOR_SPACE,
        {
            "ColorSpace": lambda pdf: Array(
                [Name.DeviceN, Array([Name.A, Name.B]), Name.DeviceRGB, 0]
            )
        },
    ),
    "indexed_jpeg": (
        UnsupportedImageReason.COLOR_SPACE,
        {
            "ColorSpace": lambda pdf: Array(
                [Name.Indexed, Name.DeviceRGB, 255, String(bytes(768))]
            )
        },
    ),
    "short_palette": (
        UnsupportedImageReason.COLOR_SPACE,
        {
            "Filter": lambda pdf: Name.FlateDecode,
            "ColorSpace": lambda pdf: Array(
                [Name.Indexed, Name.DeviceRGB, 255, String(bytes(30))]
            ),
        },
    ),
    "lab_icc": (
        UnsupportedImageReason.COLOR_SPACE,
        {"ColorSpace": lambda pdf: _icc_space(pdf, 3, b"Lab ")},
    ),
    "inverted_decode": (
        UnsupportedImageReason.DECODE,
        {"Decode": lambda pdf: Array([1, 0, 1, 0, 1, 0])},
    ),
    "color_transform_0": (
        UnsupportedImageReason.DECODE,
        {"DecodeParms": lambda pdf: Dictionary(ColorTransform=0)},
    ),
    "width_mismatch": (
        UnsupportedImageReason.JPEG_ENCODING,
        {"Width": lambda pdf: SIZE[0] + 1},
    ),
    "height_mismatch": (
        UnsupportedImageReason.JPEG_ENCODING,
        {"Height": lambda pdf: SIZE[1] - 1},
    ),
    "component_mismatch": (
        UnsupportedImageReason.JPEG_ENCODING,
        {"ColorSpace": lambda pdf: Name.DeviceGray},
    ),
}


@pytest.mark.parametrize("case", UNSUPPORTED)
def test_unsupported_reason(pdf, case):
    reason, entries = UNSUPPORTED[case]
    image = _image(
        pdf,
        **{key: value(pdf) for key, value in entries.items()},
    )

    support = inspect_image(image)

    assert support.unsupported_reason == reason
    assert support.components is None
    assert support.jpeg_quality is None


def test_rgb_encoded_jpeg_is_rejected(pdf):
    image = _image(pdf, _jpeg(keep_rgb=True))

    assert (
        inspect_image(image).unsupported_reason
        == UnsupportedImageReason.JPEG_ENCODING
    )


@pytest.mark.parametrize(
    ("data", "error_name"),
    [
        (b"\xff\xd8bozuk", "SyntaxError"),
        (b"", "SyntaxError"),
        (_jpeg()[:100], "OSError"),
    ],
    ids=["corrupt", "empty", "truncated_header"],
)
def test_broken_jpeg_is_unreadable(pdf, data, error_name):
    support = inspect_image(_image(pdf, data))

    assert support.unsupported_reason == UnsupportedImageReason.UNREADABLE
    assert support.error_name == error_name


def test_absurd_dimensions_are_unreadable(pdf):
    image = _samples(pdf, Width=100_000, Height=100_000)

    assert (
        inspect_image(image).unsupported_reason
        == UnsupportedImageReason.UNREADABLE
    )


def test_undecodable_icc_profile_is_unreadable(pdf):
    space = _icc_space(pdf, 3, b"RGB ")
    space[1].Filter = Name("/Bilinmeyen")

    support = inspect_image(_image(pdf, ColorSpace=space))

    assert support.unsupported_reason == UnsupportedImageReason.UNREADABLE
    assert support.error_name == "PdfError"


def test_given_stream_bytes_are_used(pdf):
    image = _image(pdf, b"bozuk")

    assert inspect_image(image, _jpeg()).unsupported_reason is None


@pytest.mark.parametrize("mode", ["RGB", "L"])
@pytest.mark.parametrize("quality", [30, 60, 78, 88, 95])
def test_jpeg_quality_is_recovered(pdf, mode, quality):
    color_space = Name.DeviceRGB if mode == "RGB" else Name.DeviceGray
    image = _image(
        pdf,
        _jpeg(mode, quality=quality),
        ColorSpace=color_space,
    )

    assert inspect_image(image).jpeg_quality == pytest.approx(
        quality,
        abs=QUALITY_TOLERANCE,
    )


@pytest.mark.parametrize(
    ("table", "expected"),
    [([1] * 64, 100), ([255] * 64, 1), (list(range(1, 65)), None)],
    ids=["finest", "coarsest", "non_standard"],
)
def test_non_standard_table_gives_quality_in_range(pdf, table, expected):
    # quality=100 ölçeği tabloları olduğu gibi bırakmaz; "keep" dışı
    # her sayısal kalite verilen tabloları ölçekler, 50 ölçek %100'dür.
    image = _image(
        pdf,
        _jpeg(quality=50, qtables=[table, table]),
    )

    quality = inspect_image(image).jpeg_quality

    assert 1 <= quality <= 100

    if expected is not None:
        assert quality == expected


@pytest.mark.parametrize(
    ("filters", "encode"),
    [
        (Name.FlateDecode, zlib.compress),
        (
            Array([Name.ASCIIHexDecode, Name.FlateDecode]),
            lambda data: zlib.compress(data).hex().encode() + b">",
        ),
        (None, bytes),
    ],
    ids=["flate", "chain", "raw"],
)
def test_lossless_samples_are_read(pdf, filters, encode):
    pixels = random.Random(3).randbytes(SIZE[0] * SIZE[1] * 3)
    image = _image(pdf, encode(pixels))
    del image.Filter

    if filters is not None:
        image.Filter = filters

    support = inspect_image(image)

    assert support.encoding == ImageEncoding.SAMPLES
    assert read_image_source(image, support).data == pixels


def test_missing_samples_are_not_padded(pdf):
    image = _samples(pdf, components=2)

    with pytest.raises(ValueError, match="eksik"):
        read_image_source(image, inspect_image(image))


def test_palette_is_extended_to_every_index(pdf):
    space = Array([Name.Indexed, Name.DeviceRGB, 1, String(b"\0\0\0RGB")])
    image = _samples(pdf, components=1, ColorSpace=space)

    source = read_image_source(image, inspect_image(image))

    assert source.components == 3
    assert source.palette == b"\0\0\0" + b"RGB" * 255


@pytest.mark.parametrize("transform", [False, True], ids=["plain", "ycck"])
def test_photoshop_cmyk_decode_is_accepted(pdf, transform):
    data = bytearray(_jpeg("CMYK"))

    if transform:
        data[data.index(b"Adobe") + 11] = 2

    image = _image(
        pdf,
        bytes(data),
        ColorSpace=Name.DeviceCMYK,
        Decode=Array([1, 0] * 4),
    )

    assert inspect_image(image).unsupported_reason is None


def test_jpx_dimensions_and_mode_must_match(pdf):
    output = BytesIO()
    Image.new("RGB", SIZE).save(output, "JPEG2000")
    image = _image(pdf, output.getvalue(), Filter=Name.JPXDecode)

    assert inspect_image(image).encoding == ImageEncoding.JPX

    image.ColorSpace = Name.DeviceGray
    assert (
        inspect_image(image).unsupported_reason
        == UnsupportedImageReason.JPEG_ENCODING
    )


def test_soft_mask_must_be_lossless_gray(pdf):
    gray = _samples(pdf, components=1, ColorSpace=Name.DeviceGray)
    jpeg = _image(pdf, _jpeg("L"), ColorSpace=Name.DeviceGray)

    assert inspect_soft_mask(gray).unsupported_reason is None
    assert (
        inspect_soft_mask(jpeg).unsupported_reason
        == UnsupportedImageReason.MASK
    )


def test_support_does_not_modify_the_image(pdf):
    image = _image(pdf)
    before = image.read_raw_bytes(), list(image.keys())

    inspect_image(image)

    assert (image.read_raw_bytes(), list(image.keys())) == before
