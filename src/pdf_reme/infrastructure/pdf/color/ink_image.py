"""Gri görüntünün siyah-beyaza indirilmesi."""

import cv2
import numpy as np
from PIL import Image

# Kâğıt aranırken bakılan küçük görüntünün uzun kenarı ve penceresi.
_SMALL_SIDE = 800
_WINDOW = 41
# Çevresindeki kâğıdın bu oranından koyu nokta mürekkeptir.
_MAX_INK_RATIO = 0.68
# Kâğıt kadar açık noktaların en az bu payı kapladığı görüntü belgedir;
# ötesi fotoğraftır.
_PAPER_RATIO = 0.85
_MIN_PAPER_AREA = 0.6
_DARKEST_PAPER = 90
# Fotoğrafın noktalarla verileceği en yüksek çözünürlük (DPI).
_DITHER_DPI = 150


def to_ink(gray: np.ndarray, dpi: float | None) -> np.ndarray:
    """True: siyah. Belgede yerel eşik, fotoğrafta nokta dağılımı
    kullanılır; fotoğrafın boyutu küçülebilir."""
    ratio = gray / _paper(gray)

    if (ratio >= _PAPER_RATIO).mean() >= _MIN_PAPER_AREA:
        return ratio < _MAX_INK_RATIO

    if dpi is not None and dpi > _DITHER_DPI:
        scale = _DITHER_DPI / dpi
        height, width = gray.shape
        gray = cv2.resize(
            gray,
            (max(1, round(width * scale)), max(1, round(height * scale))),
            interpolation=cv2.INTER_AREA,
        )

    # Pillow, "1" kipine çevirirken Floyd-Steinberg uygular.
    return ~np.asarray(Image.fromarray(gray).convert("1"))


def _paper(gray: np.ndarray) -> np.ndarray:
    """Her noktanın çevresindeki kâğıdın tonu."""
    height, width = gray.shape
    scale = min(1.0, _SMALL_SIDE / max(height, width))
    small = cv2.resize(
        gray,
        (max(1, round(width * scale)), max(1, round(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    paper = cv2.dilate(small, np.ones((_WINDOW, _WINDOW), np.uint8))
    paper = cv2.blur(paper, (_WINDOW, _WINDOW))

    return np.maximum(
        _DARKEST_PAPER,
        cv2.resize(paper, (width, height), interpolation=cv2.INTER_LINEAR),
    ).astype(np.float32)
