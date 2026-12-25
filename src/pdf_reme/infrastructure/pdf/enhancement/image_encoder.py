"""İyileştirilmiş görüntünün PDF görseli olarak yazılması."""

from io import BytesIO

import cv2
import numpy as np
import pikepdf
from pikepdf import Dictionary, Name, Stream
from PIL import Image

from pdf_reme.infrastructure.pdf.enhancement.image_filters import (
    FilteredImage,
)

JPEG_QUALITY = 85
# Keskinleşen harf kenarlarının bozulmadığı en düşük kalite.
_MIN_JPEG_QUALITY = 75

_ROWS_PER_STRIP = 278
_STRIP_OFFSETS = 273
_STRIP_BYTE_COUNTS = 279


def encode_image(
    pdf: pikepdf.Pdf,
    image: FilteredImage,
    source_quality: int | None = None,
) -> Stream:
    """Gri ve renkli görüntü JPEG, siyah-beyaz görüntü CCITT G4 olur.

    Kaynak düşük kaliteli JPEG ise daha yükseği yalnızca kaynağın
    bozulmalarını saklar."""
    height, width = image.pixels.shape[:2]

    if image.is_bilevel:
        data = _group4(image.pixels)
        coding = Dictionary(
            Filter=Name.CCITTFaxDecode,
            DecodeParms=Dictionary(K=-1, Columns=width, Rows=height),
            BitsPerComponent=1,
        )
    else:
        quality = max(
            _MIN_JPEG_QUALITY, min(JPEG_QUALITY, source_quality or JPEG_QUALITY)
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


def _jpeg(pixels: np.ndarray, quality: int) -> bytes:
    if pixels.ndim == 3:
        pixels = cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR)

    encoded, data = cv2.imencode(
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

    if not encoded:
        raise ValueError("Görüntü kodlanamadı.")

    return data.tobytes()


def _group4(pixels: np.ndarray) -> bytes:
    # TIFF'in beyaz saydığı 0 biti kâğıt olsun diye ters çevrilir;
    # PDF'in varsayılanı da mürekkebi siyah gösterir.
    buffer = BytesIO()
    Image.fromarray(pixels < 128).save(
        buffer,
        format="TIFF",
        compression="group4",
        tiffinfo={_ROWS_PER_STRIP: pixels.shape[0]},
    )

    with Image.open(buffer) as tiff:
        offsets = tiff.tag_v2[_STRIP_OFFSETS]
        sizes = tiff.tag_v2[_STRIP_BYTE_COUNTS]

    if len(offsets) != 1:
        raise ValueError("Görüntü tek parça kodlanamadı.")

    return buffer.getvalue()[offsets[0] : offsets[0] + sizes[0]]
