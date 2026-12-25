"""İyileştirilmiş görüntünün PDF görseli olarak yazılması."""

from dataclasses import dataclass
from io import BytesIO

import cv2
import numpy as np
import pikepdf
from pikepdf import Dictionary, Name, Stream
from PIL import Image

from pdf_reme.infrastructure.pdf.enhancement.image_filters import (
    FilteredImage,
)

JPEG_QUALITY = 82
# Keskinleşen harf kenarlarının bozulmadığı en düşük kalite.
_MIN_JPEG_QUALITY = 60
# Kaba taramada her piksel harfin parçasıdır; kaynağın düşük kalitesine
# inilmez.
COARSE_JPEG_QUALITY = 75
# JPEG 2000 taramanın keskinleşen kenarlarına ayrılan ek yer.
_JPX_GROWTH = 1.6
# Boşa yakın sayfanın birkaç satır yazısına yetecek, piksel başına bit.
_MIN_JPX_BITS = 0.05
# OpenCV oranı, sıkıştırılmamış boyutun binde biri olarak alır.
_JPX_RATE_UNIT = 1000

_ROWS_PER_STRIP = 278
_STRIP_OFFSETS = 273
_STRIP_BYTE_COUNTS = 279


@dataclass(frozen=True)
class SourceCoding:
    """Kaynak taramanın kayıplı kodlaması. Çıktıda ondan çok daha
    yükseği, dosyayı büyütüp yalnızca kaynağın bozulmalarını saklar."""

    jpeg_quality: int | None = None
    # Piksel başına bit; yalnızca belirgin kayıplı JPEG 2000 taramada.
    jpx_bits: float | None = None


def encode_image(
    pdf: pikepdf.Pdf,
    image: FilteredImage,
    source: SourceCoding,
) -> Stream:
    """Siyah-beyaz görüntü CCITT G4; gri ve renkli görüntü, kaynağı
    kayıplı JPEG 2000 ise JPEG 2000, değilse JPEG olur."""
    height, width = image.pixels.shape[:2]

    if image.is_bilevel:
        data = encode_group4(image.pixels < 128)
        coding = Dictionary(
            Filter=Name.CCITTFaxDecode,
            DecodeParms=Dictionary(K=-1, Columns=width, Rows=height),
            BitsPerComponent=1,
        )
    elif source.jpx_bits is not None:
        data = encode_jpeg2000(
            image.pixels, max(_MIN_JPX_BITS, source.jpx_bits * _JPX_GROWTH)
        )
        coding = Dictionary(Filter=Name.JPXDecode, BitsPerComponent=8)
    else:
        quality = max(
            _MIN_JPEG_QUALITY,
            min(JPEG_QUALITY, source.jpeg_quality or JPEG_QUALITY),
        )
        data = _jpeg(image.pixels, quality)
        coding = Dictionary(Filter=Name.DCTDecode, BitsPerComponent=8)

    stream = Stream(pdf, data)
    stream.Type = Name.XObject
    stream.Subtype = Name.Image
    stream.Width = width
    stream.Height = height
    stream.ColorSpace = (
        Name.DeviceGray if image.pixels.ndim == 2 else Name.DeviceRGB
    )

    for key in list(coding):
        stream[key] = coding[key]

    return stream


def encode_jpeg2000(pixels: np.ndarray, bits_per_pixel: float) -> bytes:
    raw_bits = 8 * (pixels.shape[2] if pixels.ndim == 3 else 1)
    rate = max(1, round(bits_per_pixel / raw_bits * _JPX_RATE_UNIT))

    return _encoded(
        ".jp2", pixels, [cv2.IMWRITE_JPEG2000_COMPRESSION_X1000, rate]
    )


def _jpeg(pixels: np.ndarray, quality: int) -> bytes:
    return _encoded(
        ".jpg",
        pixels,
        [
            cv2.IMWRITE_JPEG_QUALITY,
            quality,
            cv2.IMWRITE_JPEG_OPTIMIZE,
            1,
            cv2.IMWRITE_JPEG_PROGRESSIVE,
            1,
        ],
    )


def _encoded(suffix: str, pixels: np.ndarray, settings: list[int]) -> bytes:
    if pixels.ndim == 3:
        pixels = cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR)

    encoded, data = cv2.imencode(suffix, pixels, settings)

    if not encoded:
        raise ValueError("Görüntü kodlanamadı.")

    return data.tobytes()


def encode_group4(ink: np.ndarray) -> bytes:
    # TIFF'in beyaz saydığı 0 biti kâğıt olsun diye ters çevrilir;
    # PDF'in varsayılanı da mürekkebi siyah gösterir.
    buffer = BytesIO()
    Image.fromarray(ink).save(
        buffer,
        format="TIFF",
        compression="group4",
        tiffinfo={_ROWS_PER_STRIP: ink.shape[0]},
    )

    with Image.open(buffer) as tiff:
        offsets = tiff.tag_v2[_STRIP_OFFSETS]
        sizes = tiff.tag_v2[_STRIP_BYTE_COUNTS]

    if len(offsets) != 1:
        raise ValueError("Görüntü tek parça kodlanamadı.")

    return buffer.getvalue()[offsets[0] : offsets[0] + sizes[0]]
