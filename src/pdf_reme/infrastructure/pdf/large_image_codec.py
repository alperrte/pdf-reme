"""Büyük görselleri diğer iş parçacıklarını durdurmadan kodlar ve açar.

Pikseller Pillow'un verdiğiyle aynıdır: ikisi de libjpeg-turbo ve OpenJPEG
kullanır.
"""

from threading import BoundedSemaphore

import cv2
import numpy as np
from PIL import Image

# Sıra, Pillow'un alt örnekleme değerleridir.
_SAMPLING_FACTORS = (
    cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444,
    cv2.IMWRITE_JPEG_SAMPLING_FACTOR_422,
    cv2.IMWRITE_JPEG_SAMPLING_FACTOR_420,
)
# OpenJPEG açarken piksellerin birkaç katı bellek tutar (14 MP → 200 MB).
_JPX_DECODERS = BoundedSemaphore(2)


def decode_jpx(data: bytes, header: Image.Image) -> Image.Image | None:
    """`header`, aynı verinin henüz açılmamış L veya RGB görselidir.
    OpenCV açamıyorsa None döner."""
    with _JPX_DECODERS:
        pixels = cv2.imdecode(
            np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED
        )

    if (
        pixels is None
        or pixels.dtype != np.uint8
        or pixels.shape[1::-1] != header.size
        or pixels.shape[2:] != ((3,) if header.mode == "RGB" else ())
    ):
        return None

    if pixels.ndim == 3:
        pixels = cv2.cvtColor(pixels, cv2.COLOR_BGR2RGB)

    return Image.fromarray(pixels)


def encode_jpeg(image: Image.Image, quality: int, sampling: int) -> bytes:
    """L veya RGB görseli aşamalı (progressive) JPEG olarak kodlar."""
    pixels = np.asarray(image)
    settings = [
        cv2.IMWRITE_JPEG_QUALITY,
        quality,
        cv2.IMWRITE_JPEG_OPTIMIZE,
        1,
        cv2.IMWRITE_JPEG_PROGRESSIVE,
        1,
    ]

    if pixels.ndim == 3:
        pixels = cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR)
        settings += [
            cv2.IMWRITE_JPEG_SAMPLING_FACTOR,
            _SAMPLING_FACTORS[sampling],
        ]

    encoded, data = cv2.imencode(".jpg", pixels, settings)

    if not encoded:
        raise ValueError("Görsel kodlanamadı.")

    return data.tobytes()
