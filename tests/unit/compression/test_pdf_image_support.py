import random
from io import BytesIO

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, Stream, String
from PIL import Image, ImageCms

from pdf_reme.application.pdf_analysis import (
    UnsupportedImageReason,
)
from pdf_reme.infrastructure.pdf.pdf_image_support import (
    inspect_image,
    is_safe_jpeg,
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


@pytest.mark.parametrize(
    ("mode", "components", "color_space"),
    [
        ("RGB", 3, lambda pdf: Name.DeviceRGB),
        ("L", 1, lambda pdf: Name.DeviceGray),
        ("RGB", 3, lambda pdf: _cal_space(Name.CalRGB)),
        ("L", 1, lambda pdf: _cal_space(Name.CalGray)),
        ("RGB", 3, lambda pdf: _icc_space(pdf, 3, b"RGB ")),
        ("L", 1, lambda pdf: _icc_space(pdf, 1, b"GRAY")),
    ],
    ids=[
        "device_rgb",
        "device_gray",
        "cal_rgb",
        "cal_gray",
        "icc_rgb",
        "icc_gray",
    ],
)
def test_supported_color_space(pdf, mode, components, color_space):
    image = _image(pdf, _jpeg(mode), ColorSpace=color_space(pdf))

    support = inspect_image(image)

    assert support.unsupported_reason is None
    assert support.components == components
    assert support.jpeg_quality is not None


UNSUPPORTED = {
    "smask": (
        UnsupportedImageReason.MASK,
        {"SMask": _image},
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
    "flate": (
        UnsupportedImageReason.FILTER,
        {"Filter": lambda pdf: Name.FlateDecode},
    ),
    "filter_chain": (
        UnsupportedImageReason.FILTER,
        {"Filter": lambda pdf: Array([Name.FlateDecode, Name.DCTDecode])},
    ),
    "cmyk": (
        UnsupportedImageReason.COLOR_SPACE,
        {"ColorSpace": lambda pdf: Name.DeviceCMYK},
    ),
    "indexed": (
        UnsupportedImageReason.COLOR_SPACE,
        {
            "ColorSpace": lambda pdf: Array(
                [Name.Indexed, Name.DeviceRGB, 255, String(bytes(768))]
            )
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
        (b"\xff\xd8bozuk", "UnidentifiedImageError"),
        (b"", "UnidentifiedImageError"),
        (_jpeg()[:100], "OSError"),
    ],
    ids=["corrupt", "empty", "truncated_header"],
)
def test_broken_jpeg_is_unreadable(pdf, data, error_name):
    support = inspect_image(_image(pdf, data))

    assert support.unsupported_reason == UnsupportedImageReason.UNREADABLE
    assert support.error_name == error_name


def test_decompression_bomb_is_unreadable(pdf, monkeypatch):
    image = _image(pdf)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)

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


def test_output_jpeg_must_match_dictionary():
    data = _jpeg()

    assert is_safe_jpeg(data, 3, SIZE)
    assert not is_safe_jpeg(data, 1, SIZE)
    assert not is_safe_jpeg(data, 3, (SIZE[1], SIZE[0]))
    with pytest.raises(OSError):
        is_safe_jpeg(b"bozuk", 3, SIZE)


def test_support_does_not_modify_the_image(pdf):
    image = _image(pdf)
    before = image.read_raw_bytes(), list(image.keys())

    inspect_image(image)

    assert (image.read_raw_bytes(), list(image.keys())) == before
