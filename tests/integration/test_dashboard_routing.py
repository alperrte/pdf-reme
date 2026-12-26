"""Ana sayfa, dosya yönlendirme, iki dönüştürme sayfası ve yazı boyutu.

Ana pencere gerçek veri klasörüne dokunmasın diye senaryo, veri klasörü ve
ayarları geçici dizine yönlendirilmiş ayrı bir süreçte çalışır.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

PREAMBLE = r"""
import os
import sys
import time
from pathlib import Path

import pdf_reme.shared.paths.app_paths as app_paths

data = Path(os.environ["PDFREME_TEST_DATA"])
app_paths.get_app_data_dir = lambda: data

from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication, QBoxLayout, QVBoxLayout, QWidget

app = QApplication(sys.argv)
settings_dir = data / "settings"
settings_dir.mkdir(parents=True, exist_ok=True)
QCoreApplication.setOrganizationName("pdfreme_test")
QCoreApplication.setApplicationName("pdfreme_test")
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(
    QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(settings_dir)
)
assert str(settings_dir).replace("\\", "/").lower() in (
    QSettings().fileName().replace("\\", "/").lower()
)

from pdf_reme.infrastructure.database.base import Base
from pdf_reme.infrastructure.database.connection import engine
import pdf_reme.infrastructure.database.models.document  # noqa: F401

assert "pdfreme_test" in str(engine.url)
Base.metadata.create_all(bind=engine)

from PIL import Image
from pypdf import PdfWriter

from pdf_reme.presentation import app_settings
from pdf_reme.presentation.components.preview_split import PreviewSplit
from pdf_reme.presentation.pages import dashboard_page
from pdf_reme.presentation.pages.dashboard_page import DashboardPage
from pdf_reme.presentation.stylesheet import load_stylesheet, scaled_text

app_settings.set_auto_update_check(False)


def pump(ms=200):
    end = time.time() + ms / 1000
    while time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)


def make_pdf(name):
    path = data / name
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(path)
    return str(path)


def make_window():
    from pdf_reme.presentation.windows.main_window import MainWindow

    window = MainWindow()
    window.resize(1440, 900)
    window.show()
    pump()
    return window
"""

SCENARIOS = {
    "six_cards_fill_every_row": r"""
page = DashboardPage()
page.resize(1300, 800)
page.show()
pump()

assert [card._key for card in page._cards] == [
    "edit", "convert", "merge", "compress", "split", "security"
]


def rows():
    counts = {}
    for index in range(page._cards_layout.count()):
        row = page._cards_layout.getItemPosition(index)[0]
        counts[row] = counts.get(row, 0) + 1
    return sorted(counts.values())


assert rows() == [3, 3]
page.resize(800, 800)
pump()
assert rows() == [2, 2, 2]
page.resize(1000, 800)
pump()
assert rows() == [3, 3]

# Aynı genişlikte büyüyen yazı iki sütun ister.
app_settings.set_text_size("xlarge")
page.apply_theme()
assert rows() == [2, 2, 2]
""",
    "dropped_files_get_a_fitting_choice": r"""
page = DashboardPage()
area = page._drop_area
sent, notices = [], []
page.files_requested.connect(lambda key, paths: sent.append((key, paths)))
dashboard_page.AppDialog.inform = lambda *args, **kwargs: notices.append(
    kwargs["title"]
)

page._offer_files(["a.pdf"])
assert list(area._choice_buttons) == [
    "viewer", "edit", "compress", "merge", "split", "security"
]
area._choice_buttons["split"].click()
assert sent == [("split", ["a.pdf"])]
assert not area._choice_buttons

page._offer_files(["a.pdf", "b.PDF"])
assert list(area._choice_buttons) == ["merge", "pdf_to_images"]
area._cancel_button.click()
assert not area._choice_buttons
assert len(sent) == 1

page._offer_files(["a.jpg", "b.docx"])
assert sent[1:] == [("convert", ["a.jpg", "b.docx"])]
assert not notices

page._offer_files(["a.pdf", "b.jpg"])
page._offer_files(["a.zip"])
assert len(notices) == 2 and notices[0] != notices[1]
assert len(sent) == 2
""",
    "files_open_on_the_right_conversion_page": r"""
pdf = make_pdf("belge.pdf")
image = str(data / "gorsel.jpg")
Image.new("RGB", (60, 60), "white").save(image)

# (istenen sayfa, dosya, açılması gereken sayfa); yanlış yön düzeltilir.
for asked, path, expected in (
    ("pdf_to_images", pdf, "pdf_to_images"),
    ("convert", pdf, "pdf_to_images"),
    ("convert", image, "convert"),
    ("pdf_to_images", image, "convert"),
):
    window = make_window()
    window.show_page("dashboard")
    window._pages["dashboard"].files_requested.emit(asked, [path])
    pump()

    page = window._pages[expected]
    assert window.page_stack.currentWidget() is page, (asked, path)
    assert window.sidebar._buttons[expected].isChecked()
    assert page._paths == [path]
    window.close()
""",
    "text_size_choice_applies_at_once": r"""
load_stylesheet(app)
window = make_window()
window.show_page("settings")
pump()
before = app.styleSheet()

window._pages["settings"]._text_size_buttons["xlarge"].click()
pump()
assert app_settings.text_size() == "xlarge"
assert app.styleSheet() != before
assert scaled_text(100) == 130

window._pages["settings"]._text_size_buttons["normal"].click()
pump()
assert app.styleSheet() == before
window.close()
""",
    "settings_move_below_the_preview_when_narrow": r"""
settings = QWidget()
QVBoxLayout(settings)
view = QWidget()
split = PreviewSplit(QWidget(), view, settings)
split.show()

for width, direction in (
    (1000, QBoxLayout.Direction.LeftToRight),
    (700, QBoxLayout.Direction.TopToBottom),
    (1000, QBoxLayout.Direction.LeftToRight),
):
    split.resize(width, 600)
    pump(50)
    assert split._body_layout.direction() == direction, width
""",
    "tab_reaches_every_sidebar_item": r"""
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from pdf_reme.__main__ import load_fonts

load_fonts()
load_stylesheet(app)
window = make_window()
window.resize(1100, 700)
window.activateWindow()
pump(300)

sidebar = window.sidebar
visited = []
next(iter(sidebar._buttons.values())).setFocus(Qt.FocusReason.TabFocusReason)

for _ in sidebar._buttons:
    button = app.focusWidget()
    # Menü kaydığında da odaktaki öğe tam görünür.
    seen = button.visibleRegion().boundingRect()
    assert seen == button.rect(), (len(visited), seen, button.rect())
    visited.append(button)
    QTest.keyClick(button, Qt.Key.Key_Tab)
    pump(30)

names = {id(button): key for key, button in sidebar._buttons.items()}
assert [names.get(id(button)) for button in visited] == list(sidebar._buttons), [
    names.get(id(button)) for button in visited
]

# Boşluk tuşu sayfayı açar; seçili öğeye ikinci basış seçimi kaldırmaz.
for _ in range(2):
    QTest.keyClick(sidebar._buttons["library"], Qt.Key.Key_Space)
    pump(50)
    assert [k for k, b in sidebar._buttons.items() if b.isChecked()] == [
        "library"
    ]
""",
    "creating_a_page_never_opens_another_window": r"""
from PySide6.QtCore import QEvent, QObject
from pdf_reme.presentation.windows.main_window import PAGE_CLASSES

window = make_window()
shown = []


class ShowWatcher(QObject):
    def eventFilter(self, watched, event):
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QWidget)
            and watched.isWindow()
        ):
            shown.append(watched.objectName() or type(watched).__name__)
        return False


watcher = ShowWatcher()
app.installEventFilter(watcher)

for key in PAGE_CLASSES:
    window._page(key)
    assert not shown, (key, shown)
""",
    "largest_text_is_not_cut": r"""
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea
from pdf_reme.__main__ import load_fonts
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.windows.main_window import PAGE_CLASSES

load_fonts()
app_settings.set_text_size("xlarge")
load_stylesheet(app)
window = make_window()

# Geniş pencerede ayarlar önizlemenin yanındaki dar sütunda durur.
for size in (window.minimumSize(), QSize(1440, 900)):
    window.resize(size)

    for language in ("tr", "en"):
        get_language_manager().set_language(language)

        for key in PAGE_CLASSES:
            window.show_page(key)
            pump(50)
            page = window._pages[key]
            cut = [
                widget.text()
                for kind in (QLabel, QPushButton)
                for widget in page.findChildren(kind)
                if widget.isVisible()
                and widget.text()
                and widget.minimumSizeHint().width() > widget.width()
            ]
            assert not cut, (size, language, key, cut)

            # Yatay kaydırma kapalıysa taşan içeriğe ulaşılamaz.
            hidden = [
                area.widget().width() - area.viewport().width()
                for area in page.findChildren(QScrollArea)
                if area.isVisible()
                and area.widget() is not None
                and area.horizontalScrollBarPolicy()
                == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
                and area.widget().width() > area.viewport().width()
            ]
            assert not hidden, (size, language, key, hidden)
""",
}


@pytest.mark.parametrize("name", SCENARIOS)
def test_interface_scenario(name, tmp_path):
    env = os.environ | {
        "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src"),
        "PDFREME_TEST_DATA": str(tmp_path / "pdfreme_test_data"),
        "PDF_REME_DATABASE_URL": (
            f"sqlite:///{(tmp_path / 'pdfreme_test.db').as_posix()}"
        ),
        "PYTHONIOENCODING": "utf-8",
        "QT_QPA_PLATFORM": "offscreen",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            PREAMBLE + SCENARIOS[name] + "\nprint('SCENARIO OK')",
        ],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SCENARIO OK" in result.stdout
