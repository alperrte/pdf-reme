"""Sayfanın dolu yerleri: numaranın var olan içerikle çakışıp
çakışmadığını bulur."""

import logging
import math
import zlib
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pikepdf
from pikepdf import Name

from pdf_reme.application.bates.layout import (
    Placement,
    TextMetrics,
    place_text,
)
from pdf_reme.application.bates.options import BatesPosition, BatesStyle
from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import (
    PageSkipped,
    render_page,
)
from pdf_reme.infrastructure.pdf.enhancement.page_geometry import (
    PageFrame,
    Rect,
    scaling,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

logger = logging.getLogger(__name__)

# Sayfa punto başına bir pikselle çizilir; dev sayfada daha seyrek.
_MAX_PIXELS = 4_000_000
_CELL_PIXELS = 2
# Zeminden bu kadar ayrılan piksel içerik sayılır; tarama kirliliği ve
# kâğıt dokusu bunun altında kalır.
_MIN_DIFFERENCE = 40
_COLOR_STEP = 16
# Tek hücre kenar yumuşatmasından gelebilir.
_MIN_CELLS = 2
# Görünmeyen notlar: Hidden ve NoView.
_INVISIBLE_FLAGS = 2 | 32


@dataclass(frozen=True)
class PageInk:
    """Sayfanın sıkıştırılmış doluluk haritası; ilk satır üsttedir."""

    # Punto.
    width: float
    height: float
    rows: int
    columns: int
    packed: bytes

    def free_positions(
        self,
        metrics: TextMetrics,
        style: BatesStyle,
    ) -> frozenset[BatesPosition]:
        """`style` ile yazılan numaranın hiçbir içeriğe değmediği
        konumlar."""
        bits = np.unpackbits(
            np.frombuffer(zlib.decompress(self.packed), np.uint8),
            count=self.rows * self.columns,
        ).reshape(self.rows, self.columns)

        return frozenset(
            position
            for position in BatesPosition
            if self._occupied_cells(
                bits,
                place_text(
                    self.width,
                    self.height,
                    metrics,
                    replace(style, position=position),
                ),
            )
            < _MIN_CELLS
        )

    def _occupied_cells(self, bits: np.ndarray, number: Placement) -> int:
        area = Rect(
            number.left / self.width,
            number.bottom / self.height,
            (number.left + number.width) / self.width,
            (number.bottom + number.height) / self.height,
        )

        return int(bits[_cells(area, bits.shape)].sum())


def read_ink(
    page: pikepdf.Page,
    draw: Callable[[tuple[int, int]], np.ndarray],
) -> PageInk | None:
    """`draw`, sayfayı notlarıyla birlikte verilen boyutta çizer. Sayfa
    çizilemiyorsa None."""
    try:
        frame = PageFrame.of(page)
        scale = min(
            1.0, math.sqrt(_MAX_PIXELS / (frame.width * frame.height))
        )
        cells = _occupied(
            draw(
                (
                    max(1, round(frame.width * scale)),
                    max(1, round(frame.height * scale)),
                )
            )
        )
    except (PageSkipped, *PDF_OBJECT_ERRORS) as error:
        logger.warning(
            "Sayfanın doluluğu okunamadı: %s", type(error).__name__
        )

        return None

    try:
        _add_fields(cells, page, frame)
    except PDF_OBJECT_ERRORS as error:
        # Bozuk not listesi, çizilebilen içeriğin denetimini engellemesin.
        logger.warning("Form alanları okunamadı: %s", type(error).__name__)

    return PageInk(
        frame.width * frame.user_unit,
        frame.height * frame.user_unit,
        *cells.shape,
        zlib.compress(np.packbits(cells).tobytes(), 1),
    )


InkReader = Callable[[pikepdf.Page, int], PageInk | None]


@contextmanager
def open_ink_reader(source: Path) -> Iterator[InkReader]:
    """Belge çizilemiyorsa hiçbir sayfanın doluluğu bilinmez."""
    with ExitStack() as stack:
        try:
            document = stack.enter_context(open_document(source))
        except CompressionError:
            logger.warning("Belge çizilemedi; çakışma denetlenmiyor.")
            yield lambda page, index: None
            return

        yield lambda page, index: read_ink(
            page,
            lambda size: render_page(document, index, size, annotations=True),
        )


def _occupied(pixels: np.ndarray) -> np.ndarray:
    """Zemin, sayfanın en yaygın rengidir."""
    steps = pixels.reshape(-1, 3).astype(np.uint16) // _COLOR_STEP
    levels = 256 // _COLOR_STEP
    codes = (steps[:, 0] * levels + steps[:, 1]) * levels + steps[:, 2]
    common = codes == np.bincount(codes).argmax()
    background = pixels.reshape(-1, 3)[common].mean(axis=0)
    difference = np.abs(pixels - background).max(axis=2) > _MIN_DIFFERENCE
    height, width = difference.shape
    padded = np.pad(
        difference,
        ((0, -height % _CELL_PIXELS), (0, -width % _CELL_PIXELS)),
    )

    return padded.reshape(
        padded.shape[0] // _CELL_PIXELS,
        _CELL_PIXELS,
        padded.shape[1] // _CELL_PIXELS,
        _CELL_PIXELS,
    ).any(axis=(1, 3))


def _add_fields(
    cells: np.ndarray,
    page: pikepdf.Page,
    frame: PageFrame,
) -> None:
    """Boş form alanı görünmese de dolu sayılır."""
    to_page = frame.to_display @ scaling(1 / frame.width, 1 / frame.height)

    for annotation in page.obj.get("/Annots", []):
        if (
            annotation.get("/Subtype") != Name.Widget
            or "/Rect" not in annotation
            or int(annotation.get("/F", 0)) & _INVISIBLE_FLAGS
        ):
            continue

        x1, y1, x2, y2 = (float(value) for value in annotation.Rect)
        area = Rect(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
        cells[_cells(area.transform(to_page), cells.shape)] = True


def _cells(area: Rect, shape: tuple[int, int]) -> tuple[slice, slice]:
    """`area`: sayfanın eni ve boyu 1 iken."""
    rows, columns = shape

    return (
        slice(
            max(0, math.floor((1 - area.top) * rows)),
            max(0, math.ceil((1 - area.bottom) * rows)),
        ),
        slice(
            max(0, math.floor(area.left * columns)),
            max(0, math.ceil(area.right * columns)),
        ),
    )
