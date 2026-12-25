"""Arka plandaki çizim, doğrudan çizimle aynı sonucu vermeli ve bozuk
sayfada beklemede kalmamalı."""

import pikepdf
import pytest
from pikepdf import Array, Name
from PySide6.QtCore import QSize, QThread
from PySide6.QtPdf import QPdfDocument

from pdf_reme.infrastructure.pdf import page_drawing
from pdf_reme.infrastructure.pdf.page_drawing import draw_page
from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

_SIZE = QSize(200, 280)


class _Task(QThread):
    def __init__(self, function):
        super().__init__()
        self._function = function
        self.result = None

    def run(self):
        self.result = self._function()


def _in_thread(function):
    task = _Task(function)
    task.start()
    assert task.wait(30_000), "çizim bitmedi"

    return task.result


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "s.pdf"

    with pikepdf.new() as pdf:
        for color in (b"1 0 0 rg", b"0 0 1 rg"):
            page = pdf.add_blank_page(page_size=(200, 280))
            page.Contents = pdf.make_stream(color + b" 20 30 90 80 re f")

        broken = pdf.add_blank_page(page_size=(200, 280))
        broken.MediaBox = Array([Name.Bozuk])
        pdf.save(path)

    return path


def _draw_all(source, annotations=False):
    with open_document(source) as document:
        return [
            draw_page(document, index, _SIZE, annotations)
            for index in range(document.pageCount())
        ]


@pytest.mark.parametrize("annotations", [False, True])
def test_background_drawing_equals_direct_drawing(
    qapp, source, annotations, monkeypatch
):
    direct = _draw_all(source, annotations)
    used = []
    real = page_drawing._draw_in_background
    monkeypatch.setattr(
        page_drawing,
        "_draw_in_background",
        lambda *args: used.append(args) or real(*args),
    )
    drawn = _in_thread(lambda: _draw_all(source, annotations))

    assert len(used) == len(direct)
    assert drawn[:2] == direct[:2]
    assert drawn[0].pixelColor(50, 200).red() == 255
    assert drawn[1].pixelColor(50, 200).blue() == 255


def test_missing_page_returns_empty_image(qapp, source):
    def draw():
        with open_document(source) as document:
            return draw_page(document, 99, _SIZE)

    assert draw().isNull()
    assert _in_thread(draw).isNull()


def test_document_that_is_not_loaded_returns_empty_image(qapp):
    assert _in_thread(lambda: draw_page(QPdfDocument(), 0, _SIZE)).isNull()


def test_engine_stays_loaded_after_the_last_document_closes(qapp, source):
    """Motorun her belgeyle yeniden başlaması bellek kaybettirir."""
    page_drawing._keep_engine_loaded.cache_clear()
    _in_thread(lambda: _draw_all(source))

    assert page_drawing._keep_engine_loaded.cache_info().currsize == 1
