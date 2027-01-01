"""Sayfa görünümleri: tembel kurulum, arka planda çizim, klavye, dosya kilidi.

Senaryolar tek Qt uygulaması isteyen pencere öğeleriyle çalıştığı için ayrı
süreçte koşar; belgeler sentetiktir.
"""

import os
import subprocess
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[2] / "src"

PREAMBLE = r"""
import os
import sys
import time
from pathlib import Path

from pypdf import PdfWriter
from PySide6.QtCore import QSize, Qt
from PySide6.QtPdf import QPdfDocument
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from pdf_reme.presentation.widgets.page_image_loader import PageImageLoader
from pdf_reme.presentation.widgets.page_thumbnail_grid import (
    PageThumbnailView,
)
from pdf_reme.presentation.widgets.pdf_thumbnail_panel import PdfThumbnailPanel

app = QApplication(sys.argv)
folder = Path(sys.argv[1])


def pump(condition, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if condition():
            return
        time.sleep(0.005)
    raise AssertionError("koşul oluşmadı")


def make_pdf(name, count, size=(200, 280)):
    writer = PdfWriter()
    for _ in range(count):
        writer.add_blank_page(*size)
    path = folder / name
    with path.open("wb") as stream:
        writer.write(stream)
    return path


def open_pdf(path):
    document = QPdfDocument(app)
    assert document.load(str(path)) == QPdfDocument.Error.None_
    return document


def shown(view, width=420, height=600):
    view.resize(width, height)
    view.show()
    app.processEvents()
    return view
"""


def _run(scenario: str, folder: Path) -> None:
    env = dict(os.environ)
    env.update(
        USERPROFILE=str(folder),
        HOME=str(folder),
        QT_QPA_PLATFORM="offscreen",
        PYTHONIOENCODING="utf-8",
        PYTHONPATH=str(SRC_DIR),
    )

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            PREAMBLE + scenario + "\nprint('SCENARIO OK')",
            str(folder),
        ],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SCENARIO OK" in result.stdout


def test_loader_draws_only_the_latest_request_list(tmp_path):
    _run(
        r"""
document = open_pdf(make_pdf("a.pdf", 30))
loader = PageImageLoader()
ready = []
loader.image_ready.connect(lambda index, image: ready.append((index, image)))
size = QSize(100, 140)

loader.set_document(document)
loader.want([(index, size) for index in range(20)])
loader.want([(25, size), (26, size)])
pump(lambda: {index for index, _ in ready} >= {25, 26})

# İlk istek çoktan çizilmekteydi; kalan 19'u hiç çizilmedi.
assert [index for index, _ in ready] == [0, 25, 26], ready
assert all(image.size() == size for _, image in ready)

# Belge bırakılınca bekleyen ve süren istekler yanıt vermez.
ready.clear()
loader.want([(index, size) for index in range(10)])
loader.set_document(None)
for _ in range(40):
    app.processEvents()
    time.sleep(0.005)
assert not ready, ready
""",
        tmp_path,
    )


def test_views_build_only_nearby_pages_of_long_documents(tmp_path):
    _run(
        r"""
document = open_pdf(make_pdf("long.pdf", 1500))

view = shown(PageThumbnailView(), 170)
view.set_selection({2, 1400})
view.set_document(document)
assert view.page_count == 1500

for step in range(0, 41):
    bar = view.verticalScrollBar()
    bar.setValue(bar.maximum() * step // 40)
    app.processEvents()
    assert len(view._thumbs) + len(view._spare_thumbs) < 20

view.ensure_visible(1400)
pump(lambda: 1399 in view._images)
assert not view._images[1399].isNull()

# Yeniden kullanılan bileşen yeni sayfanın durumunu taşır.
page = view._thumbs[1399]
assert page.page_number == 1400 and page.property("selected") is True
assert view._thumbs[1400].property("selected") is False
""",
        tmp_path,
    )


def test_thumbnails_are_reachable_with_the_keyboard(tmp_path):
    _run(
        r"""
document = open_pdf(make_pdf("a.pdf", 40))
view = shown(PageThumbnailView(), 520)
view.set_document(document)
clicked = []
view.page_clicked.connect(clicked.append)

view.activateWindow()
view.setFocus()
pump(view.hasFocus)
assert view._columns == 3
assert view._thumbs[0].property("current") is True

QTest.keyClick(view, Qt.Key.Key_Down)
QTest.keyClick(view, Qt.Key.Key_Right)
QTest.keyClick(view, Qt.Key.Key_Space)
assert clicked == [5], clicked

QTest.keyClick(view, Qt.Key.Key_End)
QTest.keyClick(view, Qt.Key.Key_Right)
QTest.keyClick(view, Qt.Key.Key_Return)
assert clicked == [5, 40], clicked
assert view._thumbs[39].property("current") is True
assert view.verticalScrollBar().value() > 0

QTest.keyClick(view, Qt.Key.Key_Home)
assert view._thumbs[0].property("current") is True

# Odak gidince çerçeve de gider.
view.clearFocus()
assert view._thumbs[0].property("current") is False

QTest.mouseClick(view._thumbs[1], Qt.MouseButton.LeftButton)
assert clicked == [5, 40, 2], clicked
""",
        tmp_path,
    )


def test_cleared_panel_releases_the_file(tmp_path):
    _run(
        r"""
path = make_pdf("a.pdf", 25)
panel = shown(PdfThumbnailPanel(), 520)

assert panel.load(str(path)) == 25
app.processEvents()
panel.clear()
path.unlink()
assert panel.page_count == 0 and not panel._thumbs

# Bozuk dosya boş görünür, çökme olmaz.
broken = folder / "broken.pdf"
broken.write_bytes(b"%PDF-1.4 bozuk")
assert panel.load(str(broken)) == 0
panel.clear()
broken.unlink()

# Uygulamayı kapatacak dosya hiç yüklenmez.
from pdf_reme.presentation.widgets import pdf_thumbnail_panel
pdf_thumbnail_panel.can_draw = lambda _: False
assert panel.load(str(make_pdf("b.pdf", 3))) == 0
""",
        tmp_path,
    )
