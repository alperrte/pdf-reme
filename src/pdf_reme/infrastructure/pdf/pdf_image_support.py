"""Motorun güvenle yeniden kodlayabildiği görsellerin tek tanımı."""

from dataclasses import dataclass
from io import BytesIO

import pikepdf
from pikepdf import Name, StreamDecodeLevel
from PIL import Jpeg2KImagePlugin, JpegImagePlugin

from pdf_reme.application.compression.optimization import (
    ImageSource,
)
from pdf_reme.application.pdf_analysis import (
    ImageEncoding,
    UnsupportedImageReason,
)

# Pillow'un genel piksel sınırı yerine geçer: gerçek haritalar onu aşar.
# Çözme sırasındaki asıl bellek sınırı görsel optimizer'dadır.
_MAX_IMAGE_PIXELS = 1_000_000_000
_BITS_PER_COMPONENT = 8
IMAGE_MODES = {
    1: "L",
    3: "RGB",
    4: "CMYK",
}
_ICC_DATA_SPACES = {
    1: b"GRAY",
    3: b"RGB ",
    4: b"CMYK",
}
_DEVICE_SPACES = (
    (Name.DeviceGray, 1),
    (Name.DeviceRGB, 3),
    (Name.DeviceCMYK, 4),
)
_LOSSLESS_FILTERS = (
    Name.FlateDecode,
    Name.LZWDecode,
    Name.RunLengthDecode,
    Name.ASCII85Decode,
    Name.ASCIIHexDecode,
)
_INDEXED_LENGTH = 4
_MAX_INDEX = 255
# JP2 başlığındaki "renk uzayı sYCC" kutusu: örnekler RGB değildir.
_JP2_SYCC = b"colr\x01\x00\x00\x00\x00\x00\x12"
_JP2_HEADER_BYTES = 4096
_ICC_SIGNATURE = b"acsp"
_RGB_COMPONENT_IDS = tuple(b"RGB")
_YCBCR_COMPONENT_IDS = (1, 2, 3)
_ADOBE_YCBCR_TRANSFORM = 1
_ADOBE_CMYK_TRANSFORMS = (0, 2)
# PDF adları UTF-8 olmayabilir (UnicodeDecodeError ⊂ ValueError).
_INSPECTION_ERRORS = (
    pikepdf.PdfError,
    OSError,
    ValueError,
    TypeError,
    AttributeError,
    # Pillow, başlığı bozuk görselde SyntaxError verir.
    SyntaxError,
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
    encoding: ImageEncoding | None = None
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


def inspect_soft_mask(raw_image) -> ImageSupport:
    """Saydamlık yalnızca kayıpsız işlenir; ham gri örnek olmalıdır."""
    support = inspect_image(raw_image)

    if support.unsupported_reason is not None or (
        support.encoding == ImageEncoding.SAMPLES
        and raw_image.ColorSpace == Name.DeviceGray
    ):
        return support

    return _unsupported(UnsupportedImageReason.MASK)


def read_image_source(
    raw_image,
    support: ImageSupport,
) -> ImageSource:
    """Desteklenen görselin verisi. Eksik örnekte ValueError verir."""
    width, height = raw_image.Width, raw_image.Height
    raw_size = int(raw_image.get("/Length", 0))
    palette = None

    if support.encoding != ImageEncoding.SAMPLES:
        data = raw_image.read_raw_bytes()
    else:
        color_space = raw_image.ColorSpace
        components = support.components

        if _is_indexed(color_space):
            palette = _palette(color_space, components)
            components = 1

        size = width * height * components
        # RunLength yalnızca bu düzeyde açılır.
        data = raw_image.read_bytes(StreamDecodeLevel.specialized)

        if len(data) < size:
            raise ValueError("Görsel verisi eksik.")

        data = data[:size]

    return ImageSource(
        encoding=support.encoding,
        components=support.components,
        width_px=width,
        height_px=height,
        data=data,
        stream_size_bytes=raw_size,
        palette=palette,
    )


def base_color_space(raw_image):
    """Görsel paletten çıkarılınca geçerli olacak renk uzayı."""
    color_space = raw_image.ColorSpace

    return color_space[1] if _is_indexed(color_space) else color_space


def _inspect(
    raw_image,
    data: bytes | None,
) -> ImageSupport:
    if _has_unsafe_mask(raw_image):
        return _unsupported(UnsupportedImageReason.MASK)

    encoding = _encoding(raw_image)

    if encoding is None:
        return _unsupported(UnsupportedImageReason.FILTER)

    # JPX'te derinliği veri belirler; anahtar isteğe bağlıdır.
    if raw_image.get("/BitsPerComponent") != _BITS_PER_COMPONENT and not (
        encoding == ImageEncoding.JPX
        and "/BitsPerComponent" not in raw_image
    ):
        return _unsupported(UnsupportedImageReason.BITS_PER_COMPONENT)

    color_space = raw_image.get("/ColorSpace")
    indexed = _is_indexed(color_space)
    components = (
        _indexed_component_count(color_space)
        if indexed
        else _color_component_count(color_space)
    )

    if components is None or (
        indexed and encoding != ImageEncoding.SAMPLES
    ):
        return _unsupported(UnsupportedImageReason.COLOR_SPACE)

    width, height = raw_image.get("/Width"), raw_image.get("/Height")

    if not (
        isinstance(width, int)
        and isinstance(height, int)
        and width > 0
        and height > 0
        and width * height <= _MAX_IMAGE_PIXELS
    ):
        raise ValueError("Görsel boyutu geçersiz.")

    if not _is_supported_decode(
        raw_image.get("/Decode"), encoding, components, indexed
    ):
        return _unsupported(UnsupportedImageReason.DECODE)

    if encoding == ImageEncoding.SAMPLES:
        return ImageSupport(components=components, encoding=encoding)

    if not _is_default_decode_parms(
        raw_image.get("/DecodeParms"), components
    ):
        return _unsupported(UnsupportedImageReason.DECODE)

    if data is None:
        data = raw_image.read_raw_bytes()

    if encoding == ImageEncoding.JPX:
        return _inspect_jpx(data, components, (width, height))

    with JpegImagePlugin.JpegImageFile(BytesIO(data)) as image:
        if not _matches(image, components, (width, height)):
            return _unsupported(UnsupportedImageReason.JPEG_ENCODING)

        return ImageSupport(
            components=components,
            encoding=encoding,
            jpeg_quality=_jpeg_quality(image),
        )


def _has_unsafe_mask(raw_image) -> bool:
    """Saydamlık ayrı bir akıştaysa görselin kendisi güvenle işlenir.
    Renk anahtarı ve önceden çarpılmış (/Matte) renkler değişmemelidir."""
    if (
        raw_image.get("/ImageMask")
        or "/Matte" in raw_image
        or raw_image.get("/SMaskInData")
    ):
        return True

    if any(
        key in raw_image and not isinstance(raw_image[key], pikepdf.Stream)
        for key in ("/SMask", "/Mask")
    ):
        return True

    return "/SMask" in raw_image and "/Matte" in raw_image.SMask


def _encoding(raw_image) -> ImageEncoding | None:
    value = raw_image.get("/Filter")
    single = single_item(value)

    if single == Name.DCTDecode:
        return ImageEncoding.JPEG

    if single == Name.JPXDecode:
        return ImageEncoding.JPX

    if value is None:
        filters = []
    elif isinstance(value, pikepdf.Array):
        filters = list(value)
    else:
        filters = [value]

    if "/F" not in raw_image and all(
        item in _LOSSLESS_FILTERS for item in filters
    ):
        return ImageEncoding.SAMPLES

    return None


def _inspect_jpx(
    data: bytes,
    components: int,
    size: tuple[int, int],
) -> ImageSupport:
    if _JP2_SYCC in data[:_JP2_HEADER_BYTES]:
        return _unsupported(UnsupportedImageReason.COLOR_SPACE)

    with Jpeg2KImagePlugin.Jpeg2KImageFile(BytesIO(data)) as image:
        if image.mode != IMAGE_MODES[components] or image.size != size:
            return _unsupported(UnsupportedImageReason.JPEG_ENCODING)

    return ImageSupport(
        components=components,
        encoding=ImageEncoding.JPX,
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


def _is_indexed(color_space) -> bool:
    return (
        isinstance(color_space, pikepdf.Array)
        and len(color_space) == _INDEXED_LENGTH
        and color_space[0] == Name.Indexed
    )


def _indexed_component_count(color_space) -> int | None:
    components = _color_component_count(color_space[1])
    last_index = color_space[2]

    # CMYK palet nadirdir ve JPEG'e çevrilince kazancı düşüktür.
    if (
        components not in (1, 3)
        or not isinstance(last_index, int)
        or not 0 <= last_index <= _MAX_INDEX
        or len(_lookup_table(color_space)) < (last_index + 1) * components
    ):
        return None

    return components


def _lookup_table(color_space) -> bytes:
    table = color_space[3]

    return (
        table.read_bytes()
        if isinstance(table, pikepdf.Stream)
        else bytes(table)
    )


def _palette(
    color_space,
    components: int,
) -> bytes:
    """256 renge tamamlanmış palet: sınırı aşan indeks son rengi alır."""
    size = (color_space[2] + 1) * components
    table = _lookup_table(color_space)[:size]

    return table + table[-components:] * (_MAX_INDEX - color_space[2])


def _color_component_count(color_space) -> int | None:
    for name, components in _DEVICE_SPACES:
        if color_space == name:
            return components

    if not isinstance(color_space, pikepdf.Array) or not len(color_space):
        return None

    family = color_space[0]

    if family == Name.Separation:
        return 1

    if len(color_space) != 2:
        return None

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


def _is_supported_decode(
    value,
    encoding: ImageEncoding,
    components: int,
    indexed: bool,
) -> bool:
    if value is None:
        return True

    if not isinstance(value, pikepdf.Array):
        return False

    if indexed:
        return list(value) == [0, _MAX_INDEX]

    # Photoshop CMYK JPEG'i ters yazar ve bunu /Decode ile bildirir.
    # Ham değerler ve bu anahtar korunduğu için renk değişmez.
    return list(value) == [0, 1] * components or (
        encoding == ImageEncoding.JPEG
        and components == 4
        and list(value) == [1, 0] * components
    )


def _is_default_decode_parms(
    value,
    components: int,
) -> bool:
    parameters = single_item(value)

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


def single_item(value):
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
        image.layers != components
        or image.mode != IMAGE_MODES[components]
        or image.bits != _BITS_PER_COMPONENT
        or image.size != size
    ):
        return False

    if components == 4:
        # Kodlayıcı bu işareti her zaman yazar. Kaynakta yoksa bazı
        # görüntüleyiciler çıktının renklerini ters yorumlayabilir.
        return image.info.get("adobe_transform") in _ADOBE_CMYK_TRANSFORMS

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
