"""Motorun güvenle yeniden kodlayabildiği görsellerin tek tanımı."""

from dataclasses import dataclass
from io import BytesIO

import pikepdf
from pikepdf import Name
from PIL import Image

from pdf_reme.application.pdf_analysis import (
    UnsupportedImageReason,
)

_BITS_PER_COMPONENT = 8
_JPEG_MODES = {
    1: "L",
    3: "RGB",
}
_ICC_DATA_SPACES = {
    1: b"GRAY",
    3: b"RGB ",
}
_ICC_SIGNATURE = b"acsp"
_RGB_COMPONENT_IDS = tuple(b"RGB")
_YCBCR_COMPONENT_IDS = (1, 2, 3)
_ADOBE_YCBCR_TRANSFORM = 1
# PDF adları UTF-8 olmayabilir (UnicodeDecodeError ⊂ ValueError).
_INSPECTION_ERRORS = (
    pikepdf.PdfError,
    OSError,
    ValueError,
    TypeError,
    AttributeError,
    Image.DecompressionBombError,
)

# IJG (libjpeg) standart luma quantization tablosu.
_IJG_LUMA_TABLE = (
    16, 11, 10, 16, 24, 40, 51, 61,
    12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56,
    14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77,
    24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101,
    72, 92, 95, 98, 112, 100, 103, 99,
)


def _ijg_table_sum(quality: int) -> int:
    scale = 5000 // quality if quality < 50 else 200 - 2 * quality

    return sum(
        min(255, max(1, (value * scale + 50) // 100))
        for value in _IJG_LUMA_TABLE
    )


# Toplam, tablonun zigzag/doğal sıralamasından etkilenmez.
_IJG_TABLE_SUMS = {
    quality: _ijg_table_sum(quality)
    for quality in range(1, 101)
}


@dataclass(frozen=True)
class ImageSupport:
    components: int | None
    unsupported_reason: UnsupportedImageReason | None = None
    jpeg_quality: int | None = None
    # Yalnızca UNREADABLE için: log'a yazılan hata türü.
    error_name: str | None = None


def inspect_image(
    raw_image,
    data: bytes | None = None,
) -> ImageSupport:
    """Görsel yeniden kodlanabilir mi? `data` ham stream
    baytlarıdır; verilmezse yalnızca gerekirse okunur."""
    try:
        return _inspect(raw_image, data)
    except _INSPECTION_ERRORS as error:
        return ImageSupport(
            components=None,
            unsupported_reason=UnsupportedImageReason.UNREADABLE,
            error_name=type(error).__name__,
        )


def is_safe_jpeg(
    data: bytes,
    components: int,
    size: tuple[int, int],
) -> bool:
    """Motorun yazacağı JPEG, sözlükteki tanımla uyumlu mu?"""
    with Image.open(
        BytesIO(data)
    ) as image:
        return _matches(image, components, size)


def _inspect(
    raw_image,
    data: bytes | None,
) -> ImageSupport:
    if any(
        key in raw_image
        for key in (
            "/SMask",
            "/Mask",
            "/ImageMask",
        )
    ):
        return _unsupported(UnsupportedImageReason.MASK)

    if (
        raw_image.get("/BitsPerComponent")
        != _BITS_PER_COMPONENT
    ):
        return _unsupported(UnsupportedImageReason.BITS_PER_COMPONENT)

    if _single_item(raw_image.get("/Filter")) != Name.DCTDecode:
        return _unsupported(UnsupportedImageReason.FILTER)

    components = _color_component_count(
        raw_image.get("/ColorSpace")
    )

    if components is None:
        return _unsupported(UnsupportedImageReason.COLOR_SPACE)

    if not (
        _is_default_range(
            raw_image.get("/Decode"),
            components,
        )
        and _is_default_decode_parms(
            raw_image.get("/DecodeParms"),
            components,
        )
    ):
        return _unsupported(UnsupportedImageReason.DECODE)

    if data is None:
        data = raw_image.read_raw_bytes()

    size = (
        raw_image.get("/Width"),
        raw_image.get("/Height"),
    )

    with Image.open(
        BytesIO(data)
    ) as image:
        if not _matches(image, components, size):
            return _unsupported(UnsupportedImageReason.JPEG_ENCODING)

        return ImageSupport(
            components=components,
            jpeg_quality=_jpeg_quality(image),
        )


def _unsupported(
    reason: UnsupportedImageReason,
) -> ImageSupport:
    return ImageSupport(
        components=None,
        unsupported_reason=reason,
    )


def _jpeg_quality(image) -> int | None:
    """Luma tablosuna en yakın IJG kalitesi (1-100)."""
    table = image.quantization.get(image.layer[0][3])

    if not table:
        return None

    total = sum(table)

    return min(
        _IJG_TABLE_SUMS,
        key=lambda quality: abs(_IJG_TABLE_SUMS[quality] - total),
    )


def _color_component_count(color_space) -> int | None:
    if color_space == Name.DeviceRGB:
        return 3

    if color_space == Name.DeviceGray:
        return 1

    if (
        not isinstance(color_space, pikepdf.Array)
        or len(color_space) != 2
    ):
        return None

    family = color_space[0]

    if family == Name.CalRGB:
        return 3

    if family == Name.CalGray:
        return 1

    if family == Name.ICCBased:
        return _icc_component_count(
            color_space[1]
        )

    return None


def _icc_component_count(profile) -> int | None:
    if not isinstance(profile, pikepdf.Stream):
        return None

    components = profile.get("/N")

    if (
        not isinstance(components, int)
        or components not in _ICC_DATA_SPACES
        or not _is_default_range(
            profile.get("/Range"),
            components,
        )
    ):
        return None

    data = profile.read_bytes()

    if (
        data[36:40] != _ICC_SIGNATURE
        or data[16:20] != _ICC_DATA_SPACES[components]
    ):
        return None

    return components


def _is_default_range(
    value,
    components: int,
) -> bool:
    """/Decode ve ICC /Range için varsayılan: her bileşende 0-1."""
    if value is None:
        return True

    return (
        isinstance(value, pikepdf.Array)
        and list(value) == [0, 1] * components
    )


def _is_default_decode_parms(
    value,
    components: int,
) -> bool:
    parameters = _single_item(value)

    if parameters is None:
        return True

    if not isinstance(
        parameters,
        pikepdf.Dictionary,
    ):
        return False

    items = dict(parameters.items())

    return not items or (
        components == 3
        and items == {"/ColorTransform": 1}
    )


def _single_item(value):
    """Tek elemanlı diziyi elemanına indirger."""
    if (
        isinstance(value, pikepdf.Array)
        and len(value) == 1
    ):
        return value[0]

    return value


def _matches(
    image,
    components: int,
    size: tuple,
) -> bool:
    if (
        image.format != "JPEG"
        or image.layers != components
        or image.mode != _JPEG_MODES[components]
        or image.bits != _BITS_PER_COMPONENT
        or image.size != size
    ):
        return False

    return (
        components == 1
        or _is_certainly_ycbcr(image)
    )


def _is_certainly_ycbcr(image) -> bool:
    component_ids = tuple(
        layer[0]
        for layer in image.layer
    )

    if component_ids == _RGB_COMPONENT_IDS:
        return False

    if "adobe" in image.info:
        return (
            image.info.get("adobe_transform")
            == _ADOBE_YCBCR_TRANSFORM
        )

    return (
        "jfif" in image.info
        or component_ids == _YCBCR_COMPONENT_IDS
    )
