"""Sayfaya konacak görsel dosyasının okunması ve PDF nesnesine çevrilmesi.

JPEG verisi yeniden sıkıştırılmaz; yönü, çizildiği matrisle düzeltilir ve
konum gibi üst bilgileri PDF'e girmez. Öbür biçimler kayıpsız yazılır,
saydamlıkları `/SMask` olur."""

import warnings
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
from itertools import product
from pathlib import Path

import numpy as np
from pikepdf import Array, Dictionary, Name
from PIL import Image, ImageChops, ImageCms

from pdf_reme.application.editing.images import (
    ImageFormat,
    NewImage,
    Picture,
)
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.geometry import Matrix

MAX_IMAGE_PIXELS = 64_000_000
MAX_IMAGE_BYTES = 128 * 1024 * 1024
# Önizlemede ve sürüklerken gösterilen resmin en uzun kenarı.
PICTURE_SIDE = 1024
# Küçültmeden önceki kaba ön küçültme payı; `Image.thumbnail` ile aynı.
_REDUCING_GAP = 2.0
_MAX_PROFILE_BYTES = 4 * 1024 * 1024
# Renk kanalı başına denenen değerler ve gözle ayrılmayan fark.
_LEVELS = (0, 51, 102, 153, 204, 255)
_SAME_COLOR = 3
_ORIENTATION_TAG = 0x0112
_PNG_SIGNATURE_BYTES = 8
_FORMATS = {
    "JPEG": ImageFormat.JPEG,
    # Birden çok fotoğraf taşıyan telefon JPEG'i; ilki kullanılır.
    "MPO": ImageFormat.JPEG,
    "PNG": ImageFormat.PNG,
    "WEBP": ImageFormat.WEBP,
    "BMP": ImageFormat.BMP,
    "TIFF": ImageFormat.TIFF,
}
# MPO'yu JPEG okuyucusu tanır.
_OPENED_FORMATS = ("JPEG", "PNG", "WEBP", "BMP", "TIFF")
_COLOR_SPACES = {
    "1": Name.DeviceGray,
    "L": Name.DeviceGray,
    "RGB": Name.DeviceRGB,
    "CMYK": Name.DeviceCMYK,
}
_COMPONENTS = {"1": 1, "L": 1, "RGB": 3, "CMYK": 4}
_PROFILE_SPACES = {"1": "GRAY", "L": "GRAY", "RGB": "RGB ", "CMYK": "CMYK"}
# EXIF yönü → verinin birim karesinden doğru duran birim kareye.
_ORIENTATIONS = {
    1: Matrix(1, 0, 0, 1, 0, 0),
    2: Matrix(-1, 0, 0, 1, 1, 0),
    3: Matrix(-1, 0, 0, -1, 1, 1),
    4: Matrix(1, 0, 0, -1, 0, 1),
    5: Matrix(0, -1, -1, 0, 1, 1),
    6: Matrix(0, -1, 1, 0, 0, 1),
    7: Matrix(0, 1, 1, 0, 0, 0),
    8: Matrix(0, 1, -1, 0, 1, 0),
}
_JPEG_START = b"\xff\xd8"
_JPEG_END = b"\xd9"
_JPEG_SCAN = 0xDA
# Uzunluk taşımayanlar: kaçış baytı ve yeniden başlatma işaretleri.
_JPEG_STANDALONE = frozenset(
    {b"\x00", *(bytes([marker]) for marker in range(0xD0, 0xD8))}
)
# Görünümü etkileyen uygulama bölümleri: JFIF ve Adobe renk dönüşümü.
_JPEG_KEPT_SECTIONS = frozenset({0xE0, 0xEE})
_JPEG_APPLICATION = range(0xE0, 0xF0)
_JPEG_COMMENT = 0xFE
_READ_ERRORS = (
    OSError,
    ValueError,
    SyntaxError,
    TypeError,
    EOFError,
    KeyError,
    IndexError,
    OverflowError,
    MemoryError,
    Image.DecompressionBombError,
    Image.DecompressionBombWarning,
)


@dataclass(frozen=True, slots=True)
class ImageSamples:
    """Bir görsel nesnesinin sıkıştırılmış verisi ve sözlüğü."""

    data: bytes = field(repr=False)
    width: int
    height: int
    mode: str
    bits: int
    is_jpeg: bool
    # Adobe'nin CMYK JPEG'leri ters çevrilmiş saklanır.
    is_inverted: bool = False
    profile: bytes | None = field(default=None, repr=False)

    def dictionary(self) -> dict[str, object]:
        entries: dict[str, object] = {
            "/Type": Name.XObject,
            "/Subtype": Name.Image,
            "/Width": self.width,
            "/Height": self.height,
            "/ColorSpace": _COLOR_SPACES[self.mode],
            "/BitsPerComponent": self.bits,
        }
        components = _COMPONENTS[self.mode]

        if self.is_jpeg:
            entries["/Filter"] = Name.DCTDecode
        else:
            entries["/Filter"] = Name.FlateDecode
            entries["/DecodeParms"] = Dictionary(
                Predictor=15,
                Colors=components,
                BitsPerComponent=self.bits,
                Columns=self.width,
            )

        if self.is_inverted:
            entries["/Decode"] = Array([1, 0] * components)

        return entries

    @property
    def components(self) -> int:
        return _COMPONENTS[self.mode]


@dataclass(frozen=True, slots=True, eq=False)
class FileImage:
    """`NewImage.payload`: dosyadan okunan görsel."""

    samples: ImageSamples
    mask: ImageSamples | None
    digest: bytes


def load_image(source: Path | bytes | Picture) -> NewImage:
    if isinstance(source, Picture):
        return _from_picture(source)

    data = _read(source)

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)

            with Image.open(BytesIO(data), formats=_OPENED_FORMATS) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise EditRefusedError(EditRefusalReason.IMAGE_TOO_LARGE)

                return _loaded(data, image)
    except Image.DecompressionBombError as error:
        raise EditRefusedError(EditRefusalReason.IMAGE_TOO_LARGE) from error
    except _READ_ERRORS as error:
        raise EditRefusedError(EditRefusalReason.IMAGE_UNREADABLE) from error


def _from_picture(picture: Picture) -> NewImage:
    """Dosyası olmayan pikseller."""
    size = picture.width, picture.height

    if size[0] * size[1] > MAX_IMAGE_PIXELS:
        raise EditRefusedError(EditRefusalReason.IMAGE_TOO_LARGE)

    image = Image.frombuffer("RGBA", size, picture.data, "raw", "RGBA", 0, 1)
    color, alpha = _separated(image)
    samples, mask = _lossless(color, alpha, None)

    if len(samples.data) > MAX_IMAGE_BYTES:
        raise EditRefusedError(EditRefusalReason.IMAGE_TOO_LARGE)

    return NewImage(
        *size,
        ImageFormat.PNG,
        mask is not None,
        _picture(color, alpha, 1),
        Matrix.identity(),
        FileImage(samples, mask, sha256(picture.data).digest()),
    )


def _read(source: Path | bytes) -> bytes:
    if isinstance(source, bytes):
        data = source
    else:
        try:
            if source.stat().st_size > MAX_IMAGE_BYTES:
                raise EditRefusedError(EditRefusalReason.IMAGE_TOO_LARGE)

            data = source.read_bytes()
        except OSError as error:
            raise EditRefusedError(
                EditRefusalReason.IMAGE_UNREADABLE
            ) from error

    if len(data) > MAX_IMAGE_BYTES:
        raise EditRefusedError(EditRefusalReason.IMAGE_TOO_LARGE)

    return data


def _loaded(data: bytes, image: Image.Image) -> NewImage:
    format = _FORMATS[image.format]
    profile = _profile(image)
    adobe = "adobe" in image.info
    image.load()
    # Pillow TIFF'i yüklerken kendisi çevirir ve etiketi kaldırır.
    orientation = image.getexif().get(_ORIENTATION_TAG, 1)

    if format is ImageFormat.JPEG and image.mode in _COMPONENTS:
        samples = ImageSamples(
            _without_metadata(data),
            image.width,
            image.height,
            image.mode,
            8,
            is_jpeg=True,
            is_inverted=image.mode == "CMYK" and adobe,
            profile=_matching(profile, image.mode),
        )
        color, alpha, mask = image, None, None
    else:
        color, alpha = _separated(image)
        samples, mask = _lossless(color, alpha, profile)

    matrix = _ORIENTATIONS.get(orientation, _ORIENTATIONS[1])
    is_turned = not matrix.a

    return NewImage(
        image.height if is_turned else image.width,
        image.width if is_turned else image.height,
        format,
        mask is not None,
        _picture(color, alpha, orientation),
        matrix,
        FileImage(samples, mask, sha256(data).digest()),
    )


def _lossless(
    color: Image.Image, alpha: Image.Image | None, profile: bytes | None
) -> tuple[ImageSamples, ImageSamples | None]:
    return (
        _png_samples(color, _matching(profile, color.mode)),
        alpha and _png_samples(alpha, None),
    )


def _without_metadata(data: bytes) -> bytes:
    """EXIF, XMP, küçük resim ve açıklamalar atılır; sıkışmış pikseller aynı
    baytlardır. Yapısı beklenenden farklı dosya olduğu gibi kalmaz."""
    if not data.startswith(_JPEG_START):
        raise EditRefusedError(EditRefusalReason.IMAGE_UNREADABLE)

    parts = [_JPEG_START]
    position = len(_JPEG_START)

    while data[position + 1] != _JPEG_SCAN:
        marker = data[position + 1]

        if data[position] != 0xFF:
            raise EditRefusedError(EditRefusalReason.IMAGE_UNREADABLE)

        if marker == 0xFF:
            position += 1
            continue

        end = position + 2 + int.from_bytes(
            data[position + 2 : position + 4], "big"
        )

        if marker in _JPEG_KEPT_SECTIONS or (
            marker not in _JPEG_APPLICATION and marker != _JPEG_COMMENT
        ):
            parts.append(data[position:end])

        position = end

    return b"".join(parts) + data[position : _jpeg_end(data, position)]


def _jpeg_end(data: bytes, position: int) -> int:
    """İlk resmin bittiği yer; telefonlar ardına başka resimler ekler."""
    while (position := data.find(b"\xff", position)) >= 0:
        marker = data[position + 1 : position + 2]

        if marker == _JPEG_END:
            return position + 2

        if not marker or marker in _JPEG_STANDALONE:
            position += 2
        elif marker == b"\xff":
            position += 1
        else:
            # Aşamalı JPEG'de taramaların arasında tablolar bulunur.
            position += 2 + int.from_bytes(
                data[position + 2 : position + 4], "big"
            )

    return len(data)


def _separated(image: Image.Image) -> tuple[Image.Image, Image.Image | None]:
    """Renkler ve saydamlık; tamamen opaksa saydamlık None."""
    if image.mode in {"1", "L", "RGB"} and "transparency" not in image.info:
        return image, None

    if image.mode.startswith(("I", "F")):
        return _eight_bit(image), _hidden_gray(image)

    if image.mode in {"CMYK", "YCbCr", "LAB", "HSV"}:
        return image.convert("RGB"), None

    rgba = image if image.mode == "RGBA" else image.convert("RGBA")
    alpha = rgba.getchannel("A")
    is_gray = image.mode in {"1", "L", "LA", "La"}

    if alpha.getextrema() == (255, 255):
        alpha = None

    color = rgba.convert("RGB")

    return color.getchannel("R") if is_gray else color, alpha


def _hidden_gray(image: Image.Image) -> Image.Image | None:
    """16 bitlik gri PNG'de tek bir ton saydam olabilir."""
    hidden = image.info.get("transparency")

    if not isinstance(hidden, int):
        return None

    return Image.fromarray(
        np.where(np.asarray(image) == hidden, 0, 255).astype(np.uint8)
    )


def _eight_bit(image: Image.Image) -> Image.Image:
    """16 bitlik gri: üst baytlar. Kayan noktalı görselin aralığı bilinmez."""
    if image.mode == "F":
        raise EditRefusedError(EditRefusalReason.IMAGE_UNREADABLE)

    wide = image.convert("I")
    low, high = wide.getextrema()

    if low < 0 or high > 0xFFFF:
        raise EditRefusedError(EditRefusalReason.IMAGE_UNREADABLE)

    return wide.point(lambda value: value / 257).convert("L")


def _png_samples(image: Image.Image, profile: bytes | None) -> ImageSamples:
    """PNG'nin satır süzgeçleri, PDF'in 15 numaralı öngörücüsüyle aynıdır."""
    output = BytesIO()
    # Üst bilgiler ayrı bölümlerde kalır, yalnızca pikseller alınır.
    image.save(output, "PNG", icc_profile=None)

    return ImageSamples(
        b"".join(_png_chunks(output.getbuffer(), b"IDAT")),
        image.width,
        image.height,
        image.mode,
        1 if image.mode == "1" else 8,
        is_jpeg=False,
        profile=profile,
    )


def _png_chunks(data: memoryview, wanted: bytes) -> Iterator[memoryview]:
    position = _PNG_SIGNATURE_BYTES

    while position < len(data):
        length = int.from_bytes(data[position : position + 4], "big")
        kind = data[position + 4 : position + 8]

        if kind == wanted:
            yield data[position + 8 : position + 8 + length]

        position += length + 12


def _profile(image: Image.Image) -> bytes | None:
    """sRGB, PDF'in cihaz rengiyle aynı sayılır; gömülmesi gerekmez."""
    data = image.info.get("icc_profile")

    if not data or len(data) > _MAX_PROFILE_BYTES:
        return None

    try:
        profile = ImageCms.ImageCmsProfile(BytesIO(data))
        description = profile.profile.profile_description or ""
    except (OSError, TypeError, ValueError, ImageCms.PyCMSError):
        return None

    return None if "srgb" in description.lower() else data


def is_srgb(data: bytes) -> bool:
    """Profilin adına değil, verdiği renklere bakılır."""
    sample = Image.new("RGB", (len(_LEVELS) ** 3, 1))
    sample.putdata(list(product(_LEVELS, repeat=3)))

    try:
        result = ImageCms.profileToProfile(
            sample,
            ImageCms.ImageCmsProfile(BytesIO(data)),
            ImageCms.createProfile("sRGB"),
        )
    except (OSError, TypeError, ValueError, ImageCms.PyCMSError):
        return False

    extrema = ImageChops.difference(sample, result).getextrema()

    return max(high for _, high in extrema) <= _SAME_COLOR


def _matching(profile: bytes | None, mode: str) -> bytes | None:
    """Dönüştürülmüş pikselin profili artık geçerli değildir."""
    space = _PROFILE_SPACES[mode].encode()

    return profile if profile and profile[16:20] == space else None


def _picture(
    color: Image.Image, alpha: Image.Image | None, orientation: int
) -> Picture:
    small = _reduced(color).convert("RGB")

    if alpha is not None:
        small.putalpha(_reduced(alpha))

    transposed = _transposed(small, orientation).convert("RGBA")

    return Picture(transposed.width, transposed.height, transposed.tobytes())


def _reduced(image: Image.Image) -> Image.Image:
    scale = min(1.0, PICTURE_SIDE / max(image.size))

    return image.resize(
        tuple(max(1, round(side * scale)) for side in image.size),
        reducing_gap=_REDUCING_GAP,
    )


def _transposed(image: Image.Image, orientation: int) -> Image.Image:
    method = {
        2: Image.Transpose.FLIP_LEFT_RIGHT,
        3: Image.Transpose.ROTATE_180,
        4: Image.Transpose.FLIP_TOP_BOTTOM,
        5: Image.Transpose.TRANSPOSE,
        6: Image.Transpose.ROTATE_270,
        7: Image.Transpose.TRANSVERSE,
        8: Image.Transpose.ROTATE_90,
    }.get(orientation)

    return image if method is None else image.transpose(method)


def icc_dictionary(samples: ImageSamples) -> Mapping[str, object]:
    return {
        "/N": samples.components,
        "/Alternate": _COLOR_SPACES[samples.mode],
    }
