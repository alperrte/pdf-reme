"""Güncelleme penceresi, ilk açılış sorusu ve kurulumu başlatma.

Ağa çıkılmaz: denetim ve indirme sahte sınıflarla yanıtlanır.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_compression_gateway import PREAMBLE

SRC = Path(__file__).resolve().parents[2] / "src"

SETUP = r"""
import hashlib
from datetime import datetime, timezone

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QMainWindow, QPushButton, QWidget

from pdf_reme.presentation import app_settings, update_flow
from pdf_reme.presentation.update_checker import (
    UpdateChecker,
    UpdatePackage,
    UpdateResult,
)
from pdf_reme.presentation.update_downloader import DownloadError
from pdf_reme.presentation.widgets import update_dialog
from pdf_reme.presentation.widgets.app_dialog import AppDialog

CONTENT = b"kurulum" * 500_000


def package(name="PDF-REME-v9.9.9-Setup.exe"):
    return UpdatePackage(
        name,
        "https://github.com/x/" + name,
        len(CONTENT),
        hashlib.sha256(CONTENT).hexdigest(),
    )


def release(package=None, notes="- **Yeni:** madde"):
    return UpdateResult(
        "update_available",
        "9.9.9",
        "https://github.com/x/releases/tag/v9.9.9",
        datetime(2026, 12, 26, 12, tzinfo=timezone.utc),
        notes,
        package,
    )


class FakeDownloader(QObject):
    progressed = Signal(int)
    succeeded = Signal(object)
    failed = Signal(object)

    def __init__(self):
        super().__init__()
        self.is_running = False
        self.started = []

    def start(self, package, folder, *, keep_existing):
        self.is_running = True
        self.started.append((package, folder, keep_existing))
        return True

    def cancel(self):
        self.is_running = False

    def finish(self):
        package, folder, _ = self.started[-1]
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / package.name
        path.write_bytes(CONTENT)
        self.is_running = False
        self.succeeded.emit(path)
        return path


downloaders = []


def fake_downloader(parent=None):
    downloaders.append(FakeDownloader())
    return downloaders[-1]


update_dialog.UpdateDownloader = fake_downloader
update_dialog.updates_dir = lambda: data / "updates"
update_dialog.downloads_dir = lambda: data / "downloads"
opened = []
QDesktopServices.openUrl = lambda url: opened.append(url.toString()) or True

checks = []
answers = [release()]


def fake_check(self):
    checks.append(self)
    self.finished.emit(answers[0])


UpdateChecker.check = fake_check


def button(dialog, key):
    text = language.tr(key)
    found = [
        item
        for item in dialog.findChildren(QPushButton)
        if item.text() == text and item.isVisibleTo(dialog)
    ]
    assert len(found) == 1, (key, text, len(found))
    return found[0]


def shown(dialog):
    return " ".join(
        label.text()
        for label in dialog.findChildren(QLabel)
        if label.isVisibleTo(dialog)
    )


def spin(milliseconds=30):
    QTest.qWait(milliseconds)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setCentralWidget(QWidget())
        self.running = False
        self.unsaved = False
        self.closed = 0
        self.resize(900, 700)
        self.show()

    def has_running_work(self):
        return self.running

    def has_unsaved_changes(self):
        return self.unsaved

    def closeEvent(self, event):
        self.closed += 1
        super().closeEvent(event)


failures = []


def on_modal(action):
    # exec() beklerken açık pencereyle etkileşir.
    attempts = []

    def poll():
        dialog = QApplication.activeModalWidget()
        attempts.append(1)
        if dialog is None:
            if len(attempts) < 500:
                QTimer.singleShot(10, poll)
            else:
                failures.append(AssertionError("pencere açılmadı"))
            return
        try:
            action(dialog)
        except BaseException as error:
            failures.append(error)
            dialog.done(0)

    QTimer.singleShot(0, poll)
"""

POPUP = r"""
for code, ready_date, amount in (
    ("tr", "26 Aralık 2026", "0,0 / 3,3 MB"),
    ("en", "26 December 2026", "0.0 / 3.3 MB"),
):
    language.set_language(code)
    app_settings.set_skipped_update_version("")
    window = Window()
    dialog = update_dialog.UpdateDialog(
        window.centralWidget(), release(package()), current_version="1.4.0"
    )
    dialog.show()
    loader = downloaders[-1]
    assert language.tr("update.title").format(version="9.9.9") in shown(dialog)
    assert ready_date in shown(dialog) and "1.4.0" in shown(dialog)
    note = [
        label
        for label in dialog.findChildren(QLabel)
        if label.text() == "Yeni: madde"
    ]
    assert note and note[0].textFormat() == Qt.TextFormat.PlainText
    assert button(dialog, "update.download").isDefault()

    # Sürüm sayfası açılır, pencere kalır.
    button(dialog, "update.all_changes").click()
    assert opened[-1].endswith("/tag/v9.9.9") and dialog.isVisible()

    button(dialog, "update.download").click()
    assert loader.started[-1][1:] == (data / "updates", False)
    assert amount in shown(dialog)
    loader.progressed.emit(len(CONTENT) // 2)
    assert language.tr("update.percent").format(percent=50) in shown(dialog)

    # Esc önce indirmeyi iptal eder, pencere açık kalır.
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert not loader.is_running and dialog.isVisible()

    button(dialog, "update.download").click()
    button(dialog, "update.cancel").click()
    assert not loader.is_running

    for error in DownloadError:
        button(dialog, "update.download").click()
        loader.is_running = False
        loader.failed.emit(error)
        assert language.tr(f"update.error.{error.value}") in shown(dialog)
        button(dialog, "update.retry").click()
        assert loader.is_running
        button(dialog, "update.cancel").click()

    button(dialog, "update.download").click()
    path = loader.finish()
    assert language.tr("update.ready_installed") in shown(dialog)
    requested = []
    dialog.install_requested.connect(requested.append)
    spin()
    assert not requested
    button(dialog, "update.start_setup").click()
    assert requested == [path]

    button(dialog, "update.later").click()
    assert not dialog.isVisible()
    assert app_settings.skipped_update_version() == ""

    # Taşınabilir paket: İndirilenler'e, klasörü açar, hiçbir şeyi çıkarmaz.
    revealed = []
    backend_gateway = update_dialog.backend_gateway
    backend_gateway.reveal_in_folder = revealed.append
    dialog = update_dialog.UpdateDialog(
        window.centralWidget(),
        release(package("PDF-REME-v9.9.9-Portable.zip")),
    )
    dialog.show()
    button(dialog, "update.download").click()
    loader = downloaders[-1]
    assert loader.started[-1][1:] == (data / "downloads", True)
    path = loader.finish()
    assert language.tr("update.ready_portable") in shown(dialog)
    button(dialog, "update.open_folder").click()
    assert revealed == [str(path)] and not dialog.isVisible()

    # Paket yoksa sürüm sayfası; "atla" sürümü saklar.
    dialog = update_dialog.UpdateDialog(
        window.centralWidget(), release(notes="")
    )
    dialog.show()
    opened.clear()
    button(dialog, "settings.update_download").click()
    assert len(opened) == 1 and not dialog.isVisible()

    dialog = update_dialog.UpdateDialog(window.centralWidget(), release())
    dialog.show()
    button(dialog, "update.skip").click()
    assert app_settings.skipped_update_version() == "9.9.9"
    assert not dialog.isVisible()
    window.close()
"""

STARTUP = r"""
window = Window()
flow = update_flow.UpdateFlow(window)
chosen = []
flow.auto_check_chosen.connect(lambda: chosen.append(True))


def start():
    flow._prompted = False
    flow.run_startup()
    spin()


# Esc: hiçbir şey saklanmaz, istek gitmez.
on_modal(lambda dialog: QTest.keyClick(dialog, Qt.Key.Key_Escape))
start()
assert not app_settings.auto_update_check_chosen()
assert not checks and not chosen

# Kapat: seçim saklanır, istek gitmez.
on_modal(lambda dialog: button(dialog, "update.notice_off").click())
start()
assert app_settings.auto_update_check_chosen()
assert not app_settings.auto_update_check()
assert not checks and chosen == [True]

# Açık kalsın: seçim saklanır, denetlenir, yeni sürüm penceresi açılır.
QSettings().clear()


def keep(dialog):
    assert not checks
    on_modal(lambda popup: button(popup, "update.later").click())
    button(dialog, "update.notice_keep").click()


on_modal(keep)
start()
spin(100)
assert app_settings.auto_update_check_chosen()
assert app_settings.auto_update_check()
assert len(checks) == 1

# Aynı gün ikinci istek gitmez.
start()
assert len(checks) == 1


def check_again(result):
    QSettings().remove("updates/last_check")
    answers[0] = result
    before = len(checks)
    start()
    assert len(checks) == before + 1
    assert QApplication.activeModalWidget() is None


# Hata sessizdir ve zamanı saklamaz.
check_again(UpdateResult("error"))
assert app_settings.update_check_due(datetime.now(timezone.utc))
check_again(UpdateResult("up_to_date", "1.4.0"))
assert not app_settings.update_check_due(datetime.now(timezone.utc))
app_settings.set_skipped_update_version("9.9.9")
check_again(release())

# Başka bir pencere ya da süren iş varken beklenir.
app_settings.set_skipped_update_version("")
QSettings().remove("updates/last_check")
answers[0] = release()
blocker = AppDialog(
    window.centralWidget(), title="a", body="b", confirm_text="c"
)
blocker.show()
start()
assert QApplication.activeModalWidget() is blocker
window.running = True
blocker.reject()
spin(1200)
assert QApplication.activeModalWidget() is None
titles = []


def close_popup(dialog):
    titles.append(dialog.windowTitle())
    button(dialog, "update.later").click()


on_modal(close_popup)
window.running = False
spin(1300)
assert titles == [language.tr("update.title").format(version="9.9.9")]

# Kapanışta bekleyen pencere açılmaz.
window.running = True
QSettings().remove("updates/last_check")
start()
flow.shutdown()
window.running = False
spin(1300)
assert QApplication.activeModalWidget() is None
"""

INSTALL = r"""
window = Window()
launched = []
refuse = []


class FakeSetup:
    def __init__(self, path):
        if refuse:
            raise OSError("reddedildi")
        self.installing = self.ended = self.released = False
        launched.append(path)
        setups.append(self)

    def is_installing(self):
        return self.installing

    def has_ended(self):
        return self.ended

    def release(self):
        self.released = True


setups = []


flow = update_flow.UpdateFlow(window, launch=FakeSetup)


def downloaded(dialog):
    button(dialog, "update.download").click()
    return downloaders[-1].finish()


def scenario(steps):
    on_modal(steps)
    flow.show_update(release(package()))
    spin()


# İndirme biter bitmez hiçbir şey başlamaz; "Daha sonra" da başlatmaz.
def later(dialog):
    downloaded(dialog)
    spin(100)
    assert not launched
    button(dialog, "update.later").click()


scenario(later)
assert not launched and not window.closed


def tampered(dialog):
    path = downloaded(dialog)
    path.write_bytes(CONTENT[::-1])
    button(dialog, "update.start_setup").click()
    assert language.tr("update.error.verification") in shown(dialog)
    dialog.done(0)


scenario(tampered)
assert not launched


def refused(dialog):
    downloaded(dialog)
    refuse.append(True)
    button(dialog, "update.start_setup").click()
    assert dialog.isVisible()
    assert language.tr("update.launch_failed") in shown(dialog)
    refuse.clear()
    dialog.done(0)


scenario(refused)
assert not launched and not window.closed


# İzin reddedilince ya da sihirbazdan vazgeçilince uygulama açık kalır.
def declined(dialog):
    downloaded(dialog)
    button(dialog, "update.start_setup").click()
    spin(600)
    assert len(launched) == 1 and not window.closed
    assert language.tr("update.waiting_for_setup") in shown(dialog)
    assert not [
        item
        for item in dialog.findChildren(QPushButton)
        if item.isVisibleTo(dialog)
    ]

    # Beklerken Esc pencereyi kapatmaz, ikinci kurulum başlamaz.
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.isVisible()

    setups[-1].ended = True
    spin(600)
    assert dialog.isVisible() and not window.closed
    assert setups[-1].released
    assert language.tr("update.setup_ended") in shown(dialog)
    assert language.tr("update.ready_installed") in shown(dialog)

    # Yeniden denenebilir.
    button(dialog, "update.start_setup").click()
    assert len(launched) == 2
    assert language.tr("update.setup_ended") not in shown(dialog)
    setups[-1].ended = True
    spin(600)
    button(dialog, "update.later").click()


scenario(declined)
assert len(launched) == 2 and not window.closed and window.isVisible()
launched.clear()


def unsaved(dialog):
    downloaded(dialog)
    window.unsaved = True

    def go_back(question):
        assert language.tr("update.busy_body") in shown(question)
        button(question, "update.busy_back").click()

    on_modal(go_back)
    button(dialog, "update.start_setup").click()
    assert not launched and dialog.isVisible()

    on_modal(
        lambda question: button(question, "update.busy_continue").click()
    )
    button(dialog, "update.start_setup").click()
    spin(600)
    assert not window.closed
    setups[-1].installing = True


scenario(unsaved)
spin(600)
assert launched == [data / "updates" / "PDF-REME-v9.9.9-Setup.exe"]
assert window.closed == 1
assert not setups[-1].released

# Beklerken uygulama kapatılırsa izleme durur.
window = Window()
flow = update_flow.UpdateFlow(window, launch=FakeSetup)


def closed_while_waiting(dialog):
    downloaded(dialog)
    button(dialog, "update.start_setup").click()
    flow.shutdown()


scenario(closed_while_waiting)
setups[-1].installing = True
spin(600)
assert not window.closed
"""

MAIN_WINDOW = r"""
from pdf_reme.presentation.windows.main_window import MainWindow

window = MainWindow()
# Açılış denetimi senaryoda elle yürütülür.
window._startup_tasks_scheduled = True
window.show()
window.show_page("settings")
spin()
page = window._pages["settings"]

# Sayfayı yüklemek seçim sayılmaz.
assert not app_settings.auto_update_check_chosen()
assert page._auto_update_check.isChecked()

on_modal(lambda dialog: button(dialog, "update.notice_off").click())
window._update_flow.run_startup()
spin()
assert not page._auto_update_check.isChecked()

page._auto_update_check.click()
assert app_settings.auto_update_check()

assert not window.has_running_work()
assert not window.has_unsaved_changes()
for key in ("edit", "convert", "compress"):
    window.show_page(key)
spin()
assert not window.has_running_work()
assert not window.has_unsaved_changes()
window.show_page("settings")

# Elle denetim atlanan sürümü ve günlük sınırı saymaz.
app_settings.set_skipped_update_version("9.9.9")
app_settings.record_update_check(datetime.now(timezone.utc))
page._check_button.click()
spin()
assert len(checks) == 1 and page._download_button.isVisible()

titles = []


def close_popup(dialog):
    titles.append(dialog.windowTitle())
    button(dialog, "update.later").click()


on_modal(close_popup)
page._download_button.click()
spin()
assert titles == [language.tr("update.title").format(version="9.9.9")]
window.close()
"""


@pytest.mark.parametrize(
    "scenario",
    [POPUP, STARTUP, INSTALL, MAIN_WINDOW],
    ids=["popup", "startup", "install", "main_window"],
)
def test_update_ui(tmp_path, scenario):
    environment = {
        **os.environ,
        "PYTHONPATH": str(SRC),
        "PYTHONUTF8": "1",
        "QT_QPA_PLATFORM": "offscreen",
        "PDFREME_TEST_DATA": str(tmp_path / "pdfreme_test_data"),
        "PDF_REME_DATABASE_URL": (
            f"sqlite:///{(tmp_path / 'pdfreme_test.db').as_posix()}"
        ),
    }
    script = (
        PREAMBLE
        + SETUP
        + scenario
        + "\nassert not failures, failures\nprint('SCENARIO OK')"
    )

    result = subprocess.run(
        [sys.executable, "-c", script],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )

    assert result.returncode == 0 and "SCENARIO OK" in result.stdout, (
        result.stdout + result.stderr
    )
