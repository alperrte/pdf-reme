"""Düzenleyiciyi gerçek ana pencerede, fare ve klavyeyle süren yardımcı.

Senaryo ayrı süreçte ve boş bir kullanıcı profiliyle çalışır; gerçek
kütüphaneye, ayarlara ve veritabanına dokunmaz.
"""

import faulthandler
import importlib
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

SRC = Path(__file__).resolve().parents[2] / "src"
TIME_LIMIT_SECONDS = 150
WAIT_SECONDS = 30
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
_PLAIN = Qt.KeyboardModifier.NoModifier
_LEFT = Qt.MouseButton.LeftButton
_DONE = "SCENARIO OK"


def run_in_app(scenario, folder):
    """`scenario(app: EditorApp)` işlevini yeni bir süreçte çalıştırır."""
    environment = {
        **os.environ,
        **dict.fromkeys(
            ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"), str(folder)
        ),
        "PDF_REME_DATABASE_URL": (
            f"sqlite:///{(folder / 'editor_test.db').as_posix()}"
        ),
        "PYTHONPATH": os.pathsep.join((str(SRC), str(SRC.parent))),
        "PYTHONUTF8": "1",
        "QT_QPA_PLATFORM": "offscreen",
    }
    result = subprocess.run(
        [
            sys.executable,
            __file__,
            scenario.__module__,
            scenario.__name__,
            str(folder),
        ],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=TIME_LIMIT_SECONDS + 30,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert _DONE in result.stdout, result.stdout + result.stderr
    assert "Traceback" not in result.stderr, result.stderr


class EditorApp:
    def __init__(self, folder):
        self.folder = folder
        self.qt = _start(folder)

        from pdf_reme.presentation.windows.main_window import MainWindow

        self.window = MainWindow()
        self.window.resize(1440, 900)
        self.window.show()
        self.window.show_page("edit")
        self.window.activateWindow()
        self.pause()

    @property
    def page(self):
        return self.window._page("edit")

    @property
    def workspace(self):
        return self.page.workspace

    @property
    def view(self):
        return self.workspace.view

    @property
    def state(self):
        return self.workspace.state

    @property
    def order(self):
        return list(self.state.order)

    # Bekleme

    def pause(self, seconds=0.15):
        end = time.monotonic() + seconds

        while time.monotonic() < end:
            self.qt.processEvents()
            time.sleep(0.003)

    def wait(self, condition, what="beklenen durum"):
        end = time.monotonic() + WAIT_SECONDS

        while not condition():
            assert time.monotonic() < end, f"{what} oluşmadı"
            self.qt.processEvents()
            time.sleep(0.003)

    def settle(self):
        self.pause(0.05)
        self.wait(lambda: not self._is_working(), "işin bitmesi")
        self.pause()

    def _is_working(self):
        workspace = self.workspace

        # Önizleme bekleyen taslak, yanıt gelince uygulanır; yeri değişen
        # görsel, kullanıcı durunca.
        return self.page.has_running_work() or bool(
            workspace
            and (
                workspace.text._pending
                or workspace.images._is_pending
                or workspace.images.is_choosing
                or workspace.images._timer.isActive()
            )
        )

    # Belge

    def open(self, path):
        self.page.add_files([str(path)])
        self.settle()
        self.window.activateWindow()
        self.pause()

    def go_to(self, position):
        self.workspace._show_position(position)
        self.pause()

        return self.state.order[position]

    def layout(self, page_id):
        self.wait(lambda: self.view.text_of(page_id), "sayfa metni")

        return self.view.text_of(page_id)

    def text(self, page_id):
        return "\n".join(line.text for line in self.layout(page_id).lines)

    def find(self, page_id, text):
        return self.layout(page_id).find(text)[0]

    def area(self, page_id, selection):
        """Seçimin görünümdeki dikdörtgeni."""
        page = self.state.pages[page_id]
        shapes = self.view._shapes(
            page, self.view._rect_of(page_id), selection
        )

        return shapes[0].boundingRect()

    def on_page(self, page_id, x, y):
        """Sayfanın görünen halinde oranla verilen nokta."""
        area = self.view._rect_of(page_id)

        return QPointF(
            area.x() + area.width() * x, area.y() + area.height() * y
        )

    # Fare ve klavye

    def click(self, point):
        QTest.mouseClick(self.view.viewport(), _LEFT, _PLAIN, _pixel(point))
        self.pause()

    def double_click(self, point):
        self.click(point)
        QTest.mouseDClick(self.view.viewport(), _LEFT, _PLAIN, _pixel(point))
        self.pause()

    def press(self, point):
        QTest.mousePress(self.view.viewport(), _LEFT, _PLAIN, _pixel(point))

    def move(self, point):
        QTest.mouseMove(self.view.viewport(), _pixel(point))
        self.pause(0.05)

    def release(self, point):
        QTest.mouseRelease(self.view.viewport(), _LEFT, _PLAIN, _pixel(point))
        self.pause()

    def drag(self, start, end):
        self.press(start)
        self.move((start + end) / 2)
        self.move(end)
        self.release(end)

    def key(self, key, modifiers=_PLAIN):
        QTest.keyClick(self.qt.focusWidget() or self.window, key, modifiers)
        self.pause()

    def type(self, text):
        """QTest, Latin-1 dışındaki harfleri gönderemez."""
        for letter in text:
            code = ord(letter.upper()) if letter.isascii() else 0

            for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                self.qt.sendEvent(
                    self.view.input, QKeyEvent(kind, code, _PLAIN, letter)
                )

        self.pause()

    # Sık kullanılan işler

    def select_word(self, page_id, word):
        self.click(self.area(page_id, self.find(page_id, word)).center())

    def replace_word(self, page_id, word, text):
        """Metni düzenle aracıyla sözcüğe tıklar ve yenisini yazar."""
        self.select_word(page_id, word)
        self.type(text)
        self.key(Qt.Key.Key_Return)
        self.settle()

    def save_in(self, folder, name):
        """Kaydetme kutusunu doldurur; yazılan dosyayı verir."""
        popover = self.workspace.popover
        self.key(Qt.Key.Key_S, CTRL)
        self.wait(popover.isVisible, "kaydetme kutusu")
        popover.name.setText(name)
        popover._folder = folder
        popover._other.setChecked(True)
        QTest.keyClick(popover.name, Qt.Key.Key_Return)
        self.settle()

        return folder / f"{name}.pdf"

    def answer_leaving(self, choice):
        """Kaydedilmemiş değişiklik sorusunu "save", "discard" veya "cancel"
        ile yanıtlar; sorulan soruların listesini verir."""
        from pdf_reme.presentation.pages import edit_page

        asked = []
        edit_page.AppDialog.choose = staticmethod(
            lambda *_, **options: asked.append(options["title"]) or choice
        )

        return asked

    def close(self):
        self.window.close()
        self.wait(lambda: not self.window.isVisible(), "pencerenin kapanması")


def _pixel(point) -> QPoint:
    return QPointF(point).toPoint()


def _start(folder):
    from pdf_reme.shared.paths import app_paths

    app_paths.get_app_data_dir = lambda: folder / "data"
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(
        QSettings.Format.IniFormat,
        QSettings.Scope.UserScope,
        str(folder / "settings"),
    )
    application = QApplication(sys.argv[:1])
    application.setStyle("Fusion")
    application.setOrganizationName("PDF-REME-TEST")
    application.setApplicationName("PDF-REME-TEST")

    import pdf_reme.__main__ as entry
    from pdf_reme.presentation import app_settings, backend_gateway
    from pdf_reme.presentation.i18n import get_language_manager

    entry.load_fonts()
    entry.load_stylesheet(application)
    app_settings.set_auto_update_check(False)
    get_language_manager().set_language("tr")
    backend_gateway.initialize()

    return application


def _main(module, name, folder):
    faulthandler.dump_traceback_later(TIME_LIMIT_SECONDS, exit=True)
    # Qt, slot içindeki hatayı yutar; süreç yine de başarısız bitmeli.
    failures = []
    sys.excepthook = lambda *error: (
        failures.append(error),
        traceback.print_exception(*error),
    )
    scenario = getattr(importlib.import_module(module), name)

    with tempfile.TemporaryDirectory(
        dir=folder, ignore_cleanup_errors=True
    ) as work:
        app = EditorApp(Path(work))
        scenario(app)

        if app.window.isVisible():
            app.close()

        # "offscreen" eklentisi dolu panoyla kapanınca çöker; Windows çökmez.
        QApplication.clipboard().clear()

    if not failures:
        print(_DONE)


if __name__ == "__main__":
    _main(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
