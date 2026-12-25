"""Rengi çevrilen sayfaların kaynakla görsel karşılaştırması."""

from collections.abc import Callable, Mapping
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.color_mode import ColorMode
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.infrastructure.pdf.color.gray_probe import scale_ink_black
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import (
    PageSkipped,
    render_page,
)
from pdf_reme.infrastructure.pdf.pdf_page_renderer import (
    open_with_widgets,
    render_size,
)

_COMPARE_DPI = 72
# Gri belgede kanallar arasında kalabilecek yuvarlama farkı.
_MAX_CHANNEL_SPREAD = 2
# JPEG 2000 taramalarda daha küçük kareler kodlama gürültüsünü ölçer.
_BLOCK = 8
_MAX_BLOCK_DIFFERENCE = 16
# Siyah-beyazda, kaynakta bu kadar ayrışan bir ayrıntının izi kalmalıdır.
_DETAIL_BLOCK = 8
_MIN_DETAIL = 90
_MAX_FLAT = 24
_MAX_LOST_BLOCKS = 2


def changed_pages(
    source: Path,
    candidate: Path,
    modes: Mapping[int, ColorMode],
    token: CancellationToken,
    report: Callable[[float], None],
) -> set[int]:
    """`modes`: çevrilen sayfalar ve istenen renkleri. Görünümü renk
    dışında değişen veya renkli kalan sayfaları döner."""
    failed = set()

    with (
        open_with_widgets(source) as original,
        open_with_widgets(candidate) as output,
    ):
        for done, (index, mode) in enumerate(modes.items(), start=1):
            token.raise_if_cancelled()

            if not _is_same_page(original, output, index, mode):
                failed.add(index)

            report(done / len(modes))

    return failed


def _is_same_page(
    original: QPdfDocument,
    output: QPdfDocument,
    index: int,
    mode: ColorMode,
) -> bool:
    if (
        original.getAllText(index).text() != output.getAllText(index).text()
    ):
        return False

    points = original.pagePointSize(index)
    size = render_size(points.width(), points.height(), _COMPARE_DPI)

    try:
        before = render_page(original, index, size, annotations=True)
        after = render_page(output, index, size, annotations=True)
    except PageSkipped:
        return False

    if _channel_spread(after) > _MAX_CHANNEL_SPREAD:
        return False

    gray = cv2.cvtColor(before, cv2.COLOR_RGB2GRAY)
    shown = after[..., 1]

    if mode == ColorMode.BLACK_WHITE:
        return _lost_detail(gray, shown) <= _MAX_LOST_BLOCKS

    return _tone_difference(gray, shown) <= _MAX_BLOCK_DIFFERENCE


def _channel_spread(pixels: np.ndarray) -> int:
    red, green, blue = cv2.split(pixels)

    return max(
        int(cv2.absdiff(red, green).max()),
        int(cv2.absdiff(green, blue).max()),
    )


def _tone_difference(gray: np.ndarray, shown: np.ndarray) -> float:
    """En farklı karedeki ortalama fark. Mürekkep siyahının koyulaşması
    fark sayılmaz."""
    table = np.floor(scale_ink_black(np.arange(256, dtype=np.float64)))
    darkest = cv2.LUT(gray, table.astype(np.uint8))
    outside = cv2.max(cv2.subtract(darkest, shown), cv2.subtract(shown, gray))
    height, width = gray.shape
    blocks = cv2.resize(
        outside.astype(np.float32),
        (max(1, width // _BLOCK), max(1, height // _BLOCK)),
        interpolation=cv2.INTER_AREA,
    )

    return float(blocks.max())


def _lost_detail(gray: np.ndarray, shown: np.ndarray) -> int:
    """Kaynakta belirgin ayrıntısı olup çıktıda düz kalan kare sayısı."""
    near = np.ones((3, 3), np.uint8)
    # Yarım piksel kayan harf kenarı, komşu karede olduğu için kayıp değildir.
    kept = _contrast(cv2.dilate(shown, near), cv2.erode(shown, near))

    return int(
        np.count_nonzero(
            (_contrast(gray, gray) >= _MIN_DETAIL) & (kept <= _MAX_FLAT)
        )
    )


def _contrast(light: np.ndarray, dark: np.ndarray) -> np.ndarray:
    """Her karede, ilkinin en açık ve ikincinin en koyu tonu arasındaki
    fark."""
    return _blocks(light).max((1, 3)).astype(np.int16) - _blocks(dark).min(
        (1, 3)
    )


def _blocks(gray: np.ndarray) -> np.ndarray:
    height, width = gray.shape
    padded = cv2.copyMakeBorder(
        gray,
        0,
        -height % _DETAIL_BLOCK,
        0,
        -width % _DETAIL_BLOCK,
        cv2.BORDER_REPLICATE,
    )
    rows, columns = (side // _DETAIL_BLOCK for side in padded.shape)

    return padded.reshape(rows, _DETAIL_BLOCK, columns, _DETAIL_BLOCK)
