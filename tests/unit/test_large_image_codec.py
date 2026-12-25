"""Büyük JPEG 2000 görsellerini açarken bellek sınırı."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Lock
from time import sleep

import cv2
import numpy as np
from PIL import Image

from pdf_reme.infrastructure.pdf.large_image_codec import decode_jpx


def test_few_images_are_opened_at_once_and_pixels_stay_the_same(monkeypatch):
    image = Image.effect_noise((64, 48), 60)
    stored = BytesIO()
    image.save(stored, "JPEG2000", irreversible=False)
    decode = cv2.imdecode
    lock = Lock()
    running = 0
    most = 0

    def watched(*arguments):
        nonlocal running, most

        with lock:
            running += 1
            most = max(most, running)

        sleep(0.02)
        pixels = decode(*arguments)

        with lock:
            running -= 1

        return pixels

    monkeypatch.setattr(cv2, "imdecode", watched)

    with ThreadPoolExecutor(8) as executor:
        results = list(
            executor.map(
                lambda _: decode_jpx(stored.getvalue(), image), range(8)
            )
        )

    assert most == 2
    assert all(
        np.array_equal(np.asarray(result), np.asarray(image))
        for result in results
    )
