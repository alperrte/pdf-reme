"""Sayfa metninin QtPdf (PDFium) ile, bizim okuyucumuzdan bağımsız okunması."""

from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtPdf import QPdfDocument, QPdfSelection

from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

_PAGE = 0
# Harfin ortasından uzaklık; genişliğine oranla.
_SELECTION_EDGE = 0.4
_SELECTION_MARGIN = 2
# QtPdf kutuları tam puntoya yuvarlanır.
_ROUNDING = 1.0


def qt_text_between(
    path: Path, first: np.ndarray, last: np.ndarray, size: tuple[int, int]
) -> str:
    """Tek sayfalık belgede ilk harften son harfe fareyle yapılan seçimin
    metni, komşu birkaç karakterle birlikte: QtPdf yuvarladığı için uçtaki dar
    harfi kaçırabilir. Dörtgenler, `size` boyundaki sayfa görüntüsünün piksel
    koordinatlarındadır."""
    with open_document(path) as document:
        points = document.pagePointSize(_PAGE)
        scale = np.array((points.width(), points.height())) / size
        start, end = (
            ((quad[0] + quad[2]) / 2 + (quad[1] - quad[0]) * offset) * scale
            for quad, offset in (
                (first, -_SELECTION_EDGE),
                (last, _SELECTION_EDGE),
            )
        )
        selection = document.getSelection(_PAGE, QPointF(*start), QPointF(*end))

        if not selection.isValid():
            # QtPdf tek harfin üzerindeki sürüklemeyi seçim saymaz.
            middle = (first[0] + first[2]) / 2 * scale

            return _text_at(
                document,
                QPointF(*middle),
                0,
                document.getAllText(_PAGE).endIndex(),
            )

        index = max(0, selection.startIndex() - _SELECTION_MARGIN)
        length = selection.endIndex() + _SELECTION_MARGIN - index

        return document.getSelectionAtIndex(_PAGE, index, length).text()


def _text_at(
    document: QPdfDocument, point: QPointF, start: int, length: int
) -> str:
    """Kutusu noktaya değen karakterler; kutusu değmeyen yarı elenir.

    Her çağrı sayfa metnini baştan okuduğu için karakterlere tek tek bakmak
    uzun sayfada dakikalar sürer."""
    if not length:
        return ""

    selection = document.getSelectionAtIndex(_PAGE, start, length)

    if not _covers(selection, point):
        return ""

    if length == 1:
        return selection.text()

    half = length // 2

    return _text_at(document, point, start, half) + _text_at(
        document, point, start + half, length - half
    )


def _covers(selection: QPdfSelection, point: QPointF) -> bool:
    # Döndürülmüş sayfada genişlik ve yükseklik eksi gelir. Satır sonu gibi
    # karakterlerin kutusu yoktur.
    box: QRectF = selection.boundingRectangle().normalized()

    return bool(box.width() and box.height()) and box.adjusted(
        -_ROUNDING, -_ROUNDING, _ROUNDING, _ROUNDING
    ).contains(point)
