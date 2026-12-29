"""Düzenleyiciden bağımsız motorlar: QtPdf (PDFium), pypdf ve Windows'un
kendi PDF çizicisi. Kanıtlar bunlarla toplanır."""

import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pikepdf
from PIL import Image
from pypdf import PdfReader
from PySide6.QtCore import QPointF
from PySide6.QtPdf import QPdfDocument, QPdfSelection

from pdf_reme.infrastructure.pdf.enhancement.page_geometry import (
    PageFrame,
    transform_points,
)
from pdf_reme.infrastructure.pdf.pdf_page_renderer import (
    open_document,
    render_page,
)

from .matrices import Box, Point
from .reader import Glyph

# Harfin ortasından uzaklık; genişliğine oranla.
_SELECTION_EDGE = 0.4
_SELECTION_MARGIN = 2
# QtPdf kutuları tam puntoya yuvarlanır.
_ROUNDING = 1.0
_POWERSHELL = (
    Path("C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")
)
_RENDER_SCRIPT = Path(__file__).with_name("render_windows.ps1")
_RENDER_TIMEOUT_SECONDS = 60
# Kenar yumuşatmadan büyük renk farkı.
_COLOR_TOLERANCE = 8


@dataclass(frozen=True)
class QtCharacter:
    """QtPdf'in gördüğü karakter; kutusu ekran uzayında, sol alttan."""

    index: int
    text: str
    box: Box


@dataclass(frozen=True)
class ImageDifference:
    changed_inside: int
    changed_outside: int


def qt_text(path: Path, page: int) -> str:
    with open_document(path) as document:
        return document.getAllText(page).text()


def qt_characters(document: QPdfDocument, page: int) -> list[QtCharacter]:
    """Satır sonları gibi kutusu olmayan karakterler atlanır.

    Her çağrı sayfa metnini baştan okuduğu için süre karakter sayısının
    karesiyle artar; yalnızca küçük deney sayfalarında kullanılır."""
    count = document.getAllText(page).endIndex()
    found = []

    for index in range(count):
        selection = document.getSelectionAtIndex(page, index, 1)
        box = _selection_box(document, page, selection)

        if box is not None:
            found.append(QtCharacter(index, selection.text(), box))

    return found


def qt_text_around(
    document: QPdfDocument, page: int, first: np.ndarray, last: np.ndarray
) -> str:
    """İlk harften son harfe fareyle yapılan seçimin metni, komşu birkaç
    karakterle birlikte: QtPdf yuvarladığı için uçtaki dar harfi kaçırabilir.

    `first` ve `last` ekran uzayındaki harf dörtgenleridir."""
    height = document.pagePointSize(page).height()
    start, end = (
        (quad[0] + quad[2]) / 2 + (quad[1] - quad[0]) * offset
        for quad, offset in ((first, -_SELECTION_EDGE), (last, _SELECTION_EDGE))
    )
    selection = document.getSelection(
        page,
        QPointF(start[0], height - start[1]),
        QPointF(end[0], height - end[1]),
    )

    if not selection.isValid():
        # QtPdf tek harfin üzerindeki sürüklemeyi seçim saymaz.
        middle = (first[0] + first[2]) / 2

        return _qt_text_at(
            document, page, middle, 0, document.getAllText(page).endIndex()
        )

    index = max(0, selection.startIndex() - _SELECTION_MARGIN)
    count = selection.endIndex() + _SELECTION_MARGIN - index

    return document.getSelectionAtIndex(page, index, count).text()


def _qt_text_at(
    document: QPdfDocument,
    page: int,
    point: np.ndarray,
    start: int,
    count: int,
) -> str:
    """Kutusu noktaya değen karakterler; kutusu değmeyen yarı elenir.

    Her çağrı sayfa metnini baştan okuduğu için karakterlere tek tek bakmak
    uzun sayfada dakikalar sürer."""
    if not count:
        return ""

    selection = document.getSelectionAtIndex(page, start, count)
    box = _selection_box(document, page, selection)

    if box is None or not _is_near(box, point):
        return ""

    if count == 1:
        return selection.text()

    half = count // 2

    return _qt_text_at(document, page, point, start, half) + _qt_text_at(
        document, page, point, start + half, count - half
    )


def _selection_box(
    document: QPdfDocument, page: int, selection: QPdfSelection
) -> Box | None:
    """Satır sonu gibi karakterlerin kutusu yoktur."""
    height = document.pagePointSize(page).height()
    # Döndürülmüş sayfada genişlik ve yükseklik eksi gelir.
    area = selection.boundingRectangle().normalized()

    if not area.width() or not area.height():
        return None

    return Box(
        area.left(), height - area.bottom(), area.right(), height - area.top()
    )


def _is_near(box: Box, point: np.ndarray) -> bool:
    x, y = point

    return (
        box.left - _ROUNDING <= x <= box.right + _ROUNDING
        and box.bottom - _ROUNDING <= y <= box.top + _ROUNDING
    )


def pypdf_text(path: Path, page: int) -> str:
    return PdfReader(path).pages[page].extract_text()


def render_qt(path: Path, page: int, scale: float) -> np.ndarray:
    with open_document(path) as document:
        size = document.pagePointSize(page)
        pixels = round(size.width() * scale), round(size.height() * scale)

        return np.asarray(render_page(document, page, pixels))


def render_pixels(path: Path, page: int, size: tuple[int, int]) -> np.ndarray:
    with open_document(path) as document:
        return np.asarray(render_page(document, page, size))


def windows_renderer_available() -> bool:
    return _POWERSHELL.is_file()


def render_windows(path: Path, width: int) -> list[np.ndarray]:
    """Bütün sayfalar."""
    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        subprocess.run(
            [
                str(_POWERSHELL),
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(_RENDER_SCRIPT),
                "-Source",
                str(path.resolve()),
                "-Folder",
                folder,
                "-Width",
                str(width),
            ],
            check=True,
            capture_output=True,
            timeout=_RENDER_TIMEOUT_SECONDS,
        )

        return [
            _pixels(Path(folder) / f"page-{number + 1}.png")
            for number in range(len(list(Path(folder).iterdir())))
        ]


def _pixels(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        layer = image.convert("RGBA")
        page = Image.new("RGB", layer.size, "white")
        page.paste(layer, mask=layer)

        return np.asarray(page)


def image_difference(
    before: np.ndarray,
    after: np.ndarray,
    boxes: Iterable[Box],
    page_height: float,
    margin: float = 2.0,
) -> ImageDifference:
    """`boxes`: değişmesi beklenen, ekran uzayındaki alanlar."""
    if before.shape != after.shape:
        raise ValueError("Görüntü boyutları farklı.")

    change = np.abs(before.astype(np.int16) - after).max(axis=2)
    scale = before.shape[0] / page_height
    expected = np.zeros(change.shape, dtype=bool)

    for box in boxes:
        top = int((page_height - box.top - margin) * scale)
        bottom = int((page_height - box.bottom + margin) * scale) + 1
        left = int((box.left - margin) * scale)
        right = int((box.right + margin) * scale) + 1
        expected[max(0, top) : bottom, max(0, left) : right] = True

    changed = change > _COLOR_TOLERANCE

    return ImageDifference(
        int((changed & expected).sum()),
        int((changed & ~expected).sum()),
    )


def display_box(page: pikepdf.Page, points: Sequence[Point]) -> Box:
    """Kullanıcı uzayındaki noktaları çevreleyen ekran kutusu."""
    frame = PageFrame.of(page)

    return Box.around(
        tuple(map(float, point))
        for point in transform_points(frame.to_display, points)
    )


def display_boxes(page: pikepdf.Page, glyphs: Iterable[Glyph]) -> list[Box]:
    corners = display_quads(page, glyphs)

    return [
        Box(*low, *high)
        for low, high in zip(
            corners.min(axis=1).tolist(), corners.max(axis=1).tolist()
        )
    ]


def display_quads(page: pikepdf.Page, glyphs: Iterable[Glyph]) -> np.ndarray:
    """Harf başına ekran uzayında dört köşe."""
    points = [point for glyph in glyphs for point in glyph.quad]

    if not points:
        return np.empty((0, 4, 2))

    return transform_points(PageFrame.of(page).to_display, points).reshape(
        -1, 4, 2
    )
