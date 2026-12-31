"""Klavye odağı, klavyeyle açılan kartlar ve dile göre varsayılan adlar.

Sunum katmanı içe aktarılırken veri klasörünü oluşturur; bu yüzden her
senaryo geçici veri klasörüyle ayrı bir süreçte çalışır.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

PREAMBLE = r"""
import os
import sys
from pathlib import Path

import pdf_reme.shared.paths.app_paths as app_paths

data = Path(os.environ["PDFREME_TEST_DATA"])
app_paths.get_app_data_dir = lambda: data

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

app = QApplication(sys.argv)

from pypdf import PdfWriter

from pdf_reme.presentation.i18n import get_language_manager

language = get_language_manager()
language.set_language("tr")


def make_pdf(name, pages=2):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(200, 200)
    path = data / name
    writer.write(str(path))
    return str(path)
"""

FOCUS_RING = r"""
from pdf_reme.presentation.widgets.focus_ring import FocusRing, _Ring

window = QWidget()
layout = QVBoxLayout(window)
buttons = [QPushButton(str(index)) for index in range(3)]
for button in buttons:
    layout.addWidget(button)
window.show()
window.activateWindow()
app.processEvents()

ring = FocusRing(app, window)


def ringed():
    app.processEvents()
    return [
        button.text()
        for button in buttons
        if any(not r.isHidden() for r in button.findChildren(_Ring))
    ]


QTest.mouseClick(buttons[0], Qt.MouseButton.LeftButton)
assert ringed() == []

QTest.keyClick(buttons[0], Qt.Key.Key_Tab)
assert ringed() == ["1"]

buttons[1].resize(150, 60)
assert buttons[1].findChild(_Ring).geometry() == buttons[1].rect()

QTest.keyClick(buttons[1], Qt.Key.Key_Tab)
assert ringed() == ["2"]

# Odaktaki öğe silinince çerçeve de gider; sonraki odak değişimi çalışır.
import shiboken6

shiboken6.delete(buttons.pop())
QTest.keyClick(buttons[0], Qt.Key.Key_Tab)
buttons[0].setFocus(Qt.FocusReason.TabFocusReason)
assert ringed() == ["0"]

QTest.mouseClick(buttons[1], Qt.MouseButton.LeftButton)
assert ringed() == []
"""

DASHBOARD_KEYS = r"""
from pdf_reme.presentation.pages.dashboard_page import (
    DashboardActionCard,
    RecentDocumentRow,
)

card = DashboardActionCard(
    key="merge",
    title_key="sidebar.nav.merge",
    description_key="merge.description",
    icon_name="fa5s.object-group",
)
row = RecentDocumentRow(file_name="rapor.pdf", meta_text="2 sayfa")
opened = []
card.clicked.connect(opened.append)
row.open_requested.connect(lambda: opened.append("rapor.pdf"))

for widget in (card, row):
    assert widget.focusPolicy() == Qt.FocusPolicy.TabFocus
    for key in (Qt.Key.Key_Return, Qt.Key.Key_Space):
        QTest.keyClick(widget, key)
    QTest.keyClick(widget, Qt.Key.Key_A)

assert opened == ["merge", "merge", "rapor.pdf", "rapor.pdf"]
assert card.accessibleName() == language.tr("sidebar.nav.merge")
assert row.accessibleName() == "rapor.pdf"
assert row.accessibleDescription() == "2 sayfa"
"""

DEFAULT_NAMES = r"""
from pdf_reme.presentation.pages.compress_page import CompressPage
from pdf_reme.presentation.pages.merge_page import MergePage
from pdf_reme.presentation.pages.security_page import SecurityPage
from pdf_reme.presentation.widgets import task_runner

merge, compress, security = MergePage(), CompressPage(), SecurityPage()
source = make_pdf("rapor.pdf")

for page in (compress, security):
    page._add_paths([source])

pages = (merge, compress, security)
fields = (
    merge._name_input,
    compress._name_input,
    security._enc_name,
    security._dec_name,
)
turkish = [
    "birlestirilmis",
    "rapor_sikistirilmis",
    "rapor_sifreli",
    "rapor_kilitsiz",
]


def switch(code):
    language.set_language(code)
    for page in pages:
        page.retranslate_ui()
    return [field.text() for field in fields]


assert [field.text() for field in fields] == turkish
assert switch("en") == [
    "merged",
    "rapor_compressed",
    "rapor_encrypted",
    "rapor_unlocked",
]
assert switch("tr") == turkish

# Kullanıcının yazdığı ad dil değişince korunur.
for field in fields:
    field.selectAll()
    QTest.keyClicks(field, "benim")

assert switch("en") == ["benim"] * len(fields)

for page in pages:
    if hasattr(page, "shutdown"):
        page.shutdown()
task_runner.wait_for_abandoned_tasks()
"""

PAGE_COUNT_TEXT = r"""
from pdf_reme.presentation.document_format import page_count_text

assert [page_count_text(n) for n in (1, 2)] == ["1 sayfa", "2 sayfa"]
language.set_language("en")
assert [page_count_text(n) for n in (0, 1, 2)] == [
    "0 pages", "1 page", "2 pages",
]
"""

SPLIT_SUFFIXES = r"""
from pdf_reme.infrastructure.database.base import Base
from pdf_reme.infrastructure.database.connection import engine
import pdf_reme.infrastructure.database.models.document  # noqa: F401

Base.metadata.create_all(bind=engine)

from pdf_reme.presentation import backend_gateway as gw

documents = gw.split_pdf(
    gw.SplitRequest(
        make_pdf("rapor.pdf"),
        "pages",
        "report",
        expression="1",
        selected_suffix="_selected",
        rest_suffix="_remaining",
    )
)
assert [document.display_name for document in documents] == [
    "report_selected.pdf",
    "report_remaining.pdf",
]
"""

SMALL_WINDOW = r"""
from PySide6.QtCore import QEvent

from pdf_reme.presentation.pages.security_page import SecurityPage
from pdf_reme.presentation.pages.viewer_page import ViewerPage
from pdf_reme.presentation.widgets.sidebar import Sidebar


def settle():
    for _ in range(5):
        app.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        app.processEvents()


# Alçak pencerede şifreleme alanları ezilmez, form kayar.
page = SecurityPage()
page.resize(850, 420)
page.show()
page._add_paths([make_pdf("a.pdf")])
settle()
for field in (page._enc_password, page._enc_confirm, page._enc_owner):
    assert field.height() >= field.sizeHint().height()
assert page._scroll.verticalScrollBar().maximum() > 0
check = page._enc_trash_library_check
assert check.width() >= check.sizeHint().width()

# Başka yerden açılan araç kenar çubuğunda görünür olur.
sidebar = Sidebar()
sidebar.resize(250, 420)
sidebar.show()
settle()
viewport = sidebar._scroll_area.viewport()
for key in ("security", "dashboard", "bates"):
    sidebar.set_active_page(key)
    button = sidebar._buttons[key]
    top = button.mapTo(viewport, button.rect().topLeft()).y()
    assert 0 <= top <= viewport.height() - button.height(), (key, top)

from pdf_reme.presentation.stylesheet import load_stylesheet

# Stil sayfası yeniden yüklenince öğelerin yüksekliği değişmez.
sidebar.resize(250, 900)
for is_compact, height in ((False, 44), (True, 36)):
    sidebar.set_compact(is_compact)
    load_stylesheet(app)
    settle()
    assert {b.height() for b in sidebar._buttons.values()} == {height}
theme = sidebar.theme_button
centers = {
    b.mapTo(sidebar, b.rect().center()).x()
    for b in (theme, sidebar._buttons["settings"])
}
assert max(centers) - min(centers) <= 1, centers

# Uzun belge adı görüntüleyiciyi pencereden geniş yapmaz.
viewer = ViewerPage()
viewer.load_document(make_pdf("b.pdf"), "Çok uzun belge adı " * 20 + ".pdf")
settle()
assert viewer.minimumSizeHint().width() < 600
page.shutdown()
"""

SIDEBAR_ICONS = r"""
from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon

from pdf_reme.presentation.theme import THEMES, get_theme_manager


def ink(icon, mode, state):
    image = icon.pixmap(QSize(32, 32), mode, state).toImage()
    pixels = (
        image.pixelColor(x, y)
        for x in range(image.width())
        for y in range(image.height())
    )

    return max(pixels, key=lambda color: color.alpha()).name()


# Qt odaktaki veya basılan öğede Active çizer; simge zeminde kaybolmamalı.
themes = get_theme_manager()
for theme, tokens in THEMES.items():
    themes.set_theme(theme)
    icon = themes.sidebar_icon("fa5s.folder")
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Active, QIcon.Mode.Selected):
        found = ink(icon, mode, QIcon.State.Off)
        assert found == tokens["sidebar_icon"].lower(), (theme, mode, found)
        assert ink(icon, mode, QIcon.State.On) == "#ffffff", (theme, mode)
"""

SIZE_TEXT = r"""
from pdf_reme.presentation.document_format import format_file_size

sizes = (500 * 1024, 4_700_000)
assert [format_file_size(size) for size in sizes] == ["500 KB", "4,5 MB"]
language.set_language("en")
assert [format_file_size(size) for size in sizes] == ["500 KB", "4.5 MB"]
"""


@pytest.mark.parametrize(
    "scenario",
    [
        pytest.param(FOCUS_RING, id="focus-ring"),
        pytest.param(DASHBOARD_KEYS, id="dashboard-keys"),
        pytest.param(DEFAULT_NAMES, id="default-names"),
        pytest.param(PAGE_COUNT_TEXT, id="page-count-text"),
        pytest.param(SPLIT_SUFFIXES, id="split-suffixes"),
        pytest.param(SMALL_WINDOW, id="small-window"),
        pytest.param(SIDEBAR_ICONS, id="sidebar-icons"),
        pytest.param(SIZE_TEXT, id="size-text"),
    ],
)
def test_scenario(tmp_path, scenario):
    data = tmp_path / "pdfreme_test"
    data.mkdir()

    result = subprocess.run(
        [sys.executable, "-c", PREAMBLE + scenario],
        env={
            **os.environ,
            "PYTHONPATH": str(Path(__file__).parents[2] / "src"),
            "PDFREME_TEST_DATA": str(data),
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONUTF8": "1",
        },
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
