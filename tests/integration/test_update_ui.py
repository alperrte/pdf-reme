"""Güncelleme penceresi, açılıştaki denetim ve kurulumu başlatma.

Ağa çıkılmaz: denetim, indirme ve güncelleyici sahte sınıflarla yanıtlanır.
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
from dataclasses import replace
from datetime import datetime, timezone

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QLabel,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QWidget,
)

from pdf_reme.infrastructure.updates.package import (
    NotEnoughSpace,
    PackageRefused,
)
from pdf_reme.presentation import app_settings, update_flow
from pdf_reme.presentation.document_format import format_file_size
from pdf_reme.presentation.runtime_paths import InstallationKind
from pdf_reme.presentation.update_checker import (
    PackageError,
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


PORTABLE_NAME = "PDF-REME-v9.9.9-Portable.zip"


def release(*packages, notes="- **Yeni:** madde", error=None):
    return UpdateResult(
        "update_available",
        "9.9.9",
        "https://github.com/x/releases/tag/v9.9.9",
        datetime(2026, 12, 26, 12, tzinfo=timezone.utc),
        notes,
        packages,
        error,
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

    def finish(self, content=CONTENT):
        package, folder, _ = self.started[-1]
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / package.name
        path.write_bytes(content)
        self.is_running = False
        self.succeeded.emit(path)
        return path


downloaders = []


def fake_downloader(parent=None):
    downloaders.append(FakeDownloader())
    return downloaders[-1]


app_root = data / "app"
app_root.mkdir(parents=True)
update_dialog.UpdateDownloader = fake_downloader
update_dialog.updates_dir = lambda: data / "updates"
update_dialog.downloads_dir = lambda: data / "downloads"
update_dialog.application_root = lambda: app_root
update_flow.updates_dir = lambda: data / "updates"
update_flow.application_root = lambda: app_root
opened = []
QDesktopServices.openUrl = lambda url: opened.append(url.toString()) or True
revealed = []
update_dialog.backend_gateway.reveal_in_folder = revealed.append

checks = []
answers = [release(package())]


def fake_check(self):
    checks.append(self)
    self.finished.emit(answers[0])


UpdateChecker.check = fake_check


def visible_buttons(dialog):
    return {
        item.text(): item
        for item in dialog.findChildren(QPushButton)
        if item.isVisibleTo(dialog)
    }


def button(dialog, key):
    text = language.tr(key)
    found = visible_buttons(dialog)
    assert text in found, (key, sorted(found))
    return found[text]


def keys(*names):
    return {language.tr(name) for name in names}


def shown(dialog):
    return " ".join(
        label.text()
        for label in dialog.findChildren(QLabel)
        if label.isVisibleTo(dialog)
    )


def spin(milliseconds=30):
    QTest.qWait(milliseconds)


def wait_until(condition):
    for _ in range(500):
        if condition():
            return
        spin(10)
    raise AssertionError("beklenen olmadı")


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
now = [100.0]


def open_dialog(result):
    dialog = update_dialog.UpdateDialog(
        window.centralWidget(),
        result,
        current_version="1.4.0",
        clock=lambda: now[0],
    )
    requested = []
    dialog.install_requested.connect(
        lambda package, path: requested.append((package, path))
    )
    dialog.show()
    return dialog, downloaders[-1], requested


window = Window()

for code, ready_date, amount in (
    ("tr", "26 Aralık 2026", "0,0 / 3,3 MB"),
    ("en", "26 December 2026", "0.0 / 3.3 MB"),
):
    language.set_language(code)
    app_settings.set_skipped_update_version("")
    opened.clear()
    setup = package()
    dialog, loader, requested = open_dialog(release(setup))
    assert language.tr("update.title") in shown(dialog)
    versions = language.tr("update.version_change")
    assert versions.format(current="1.4.0", latest="9.9.9") in shown(dialog)
    assert ready_date in shown(dialog)
    note = [
        label
        for label in dialog.findChildren(QLabel)
        if label.text() == "Yeni: madde"
    ]
    assert note and note[0].textFormat() == Qt.TextFormat.PlainText
    assert set(visible_buttons(dialog)) == keys(
        "update.later", "update.start", "update.skip", "update.view_notes"
    )
    assert button(dialog, "update.start").isDefault()

    # Sürüm sayfası açılır, pencere kalır.
    button(dialog, "update.view_notes").click()
    assert opened == ["https://github.com/x/releases/tag/v9.9.9"]
    assert dialog.isVisible()

    button(dialog, "update.start").click()
    assert loader.started[-1] == (setup, data / "updates", False)
    assert amount in shown(dialog)
    bar = [
        item
        for item in dialog.findChildren(QProgressBar)
        if item.isVisibleTo(dialog)
    ]
    assert bar[0].accessibleName() == language.tr("update.downloading")

    # Hız ve kalan süre ancak ölçüm birikince yazılır.
    speed = language.tr("update.speed").format(speed=format_file_size(875_000))
    assert speed not in shown(dialog)
    now[0] += 2
    loader.progressed.emit(len(CONTENT) // 2)
    half = language.tr("update.percent").format(percent=50)
    assert half in shown(dialog) and speed in shown(dialog)
    left = language.tr("update.remaining_seconds").format(count=2)
    assert left in shown(dialog)

    # Metin her parçada yeniden yazılmaz.
    now[0] += 0.1
    loader.progressed.emit(len(CONTENT) // 4 * 3)
    assert half in shown(dialog)

    # Esc önce indirmeyi iptal eder, pencere açık kalır.
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert not loader.is_running and dialog.isVisible()

    button(dialog, "update.start").click()
    button(dialog, "update.cancel").click()
    assert not loader.is_running

    opened.clear()
    button(dialog, "update.start").click()

    for error in DownloadError:
        loader.is_running = False
        loader.failed.emit(error)
        assert language.tr(f"update.error.{error.value}") in shown(dialog)
        assert set(visible_buttons(dialog)) == keys(
            "update.later", "update.retry", "update.manual_download"
        )
        assert button(dialog, "update.retry").isDefault()
        button(dialog, "update.retry").click()
        assert loader.is_running

    assert not opened

    # Kurulum dosyası inince başka tıklama gerekmez.
    path = loader.finish()
    assert requested == [(setup, path)]
    assert language.tr("update.verifying") in shown(dialog)
    assert not visible_buttons(dialog)

    # Hazır paketle yeniden denemek yeniden indirmez.
    downloads = len(loader.started)
    dialog.show_ready("update.ready.unsaved")
    assert language.tr("update.ready.unsaved") in shown(dialog)
    button(dialog, "update.install").click()
    assert requested == [(setup, path)] * 2
    assert len(loader.started) == downloads

    dialog.show_ready("update.ready.setup_ended")
    button(dialog, "update.later").click()
    assert not dialog.isVisible()
    assert app_settings.skipped_update_version() == ""

    # Kurulamayan yayında kendiliğinden hiçbir adres açılmaz.
    for error in PackageError:
        opened.clear()
        dialog, loader, requested = open_dialog(
            release(notes="", error=error)
        )
        button(dialog, "update.start").click()
        assert language.tr(f"update.error.{error.value}") in shown(dialog)
        assert set(visible_buttons(dialog)) == keys(
            "update.later", "update.manual_download"
        )
        assert not opened and not loader.started
        button(dialog, "update.manual_download").click()
        assert len(opened) == 1 and dialog.isVisible()
        button(dialog, "update.later").click()

    # Geliştirme kopyası: iki paket, kurulum yok.
    setup, portable = package(), package(PORTABLE_NAME)

    for key, chosen in (
        ("update.download_setup", setup),
        ("update.download_portable", portable),
    ):
        dialog, loader, requested = open_dialog(release(setup, portable))
        assert language.tr("update.source_notice") in shown(dialog)
        assert button(dialog, "update.download_setup").isDefault()
        button(dialog, key).click()
        assert loader.started[-1] == (chosen, data / "downloads", True)
        path = loader.finish()
        assert language.tr("update.saved.source") in shown(dialog)
        assert not requested
        button(dialog, "update.open_folder").click()
        assert revealed[-1] == str(path) and not dialog.isVisible()

    # Ayrı kimlikteki sürüm yalnızca indirilir; kurulum istenmez.
    for version, notice in (
        ("9.9.9", "update.side_by_side.stable"),
        ("9.9.9-rc.1", "update.side_by_side.preview"),
    ):
        for chosen in (package(), package(PORTABLE_NAME)):
            dialog, loader, requested = open_dialog(
                replace(release(chosen), version=version, side_by_side=True)
            )
            assert language.tr(notice) in shown(dialog)
            labelled = language.tr("app.prerelease") in shown(dialog)
            assert labelled is ("-" in version)
            button(dialog, "update.download").click()
            assert loader.started[-1] == (chosen, data / "downloads", True)
            loader.finish()
            assert language.tr("update.saved.side_by_side") in shown(dialog)
            assert not requested
            dialog.done(0)

    dialog, _, _ = open_dialog(release(package()))
    button(dialog, "update.skip").click()
    assert app_settings.skipped_update_version() == "9.9.9"
    assert not dialog.isVisible()

window.close()
"""

PORTABLE = r"""
window = Window()
portable = package(PORTABLE_NAME)
prepared = []
proceed = threading.Event()
problem = []


def fake_prepare(archive, root, top_folder, report, token):
    prepared.append((archive, root, top_folder))
    report(40)
    while not proceed.wait(0.01):
        token.raise_if_cancelled()
    if problem:
        raise problem[0]


update_dialog.prepare_update = fake_prepare


def start(root=app_root):
    dialog = update_dialog.UpdateDialog(
        window.centralWidget(), release(portable), app_root=root
    )
    requested = []
    dialog.install_requested.connect(
        lambda package, path: requested.append((package, path))
    )
    dialog.show()
    button(dialog, "update.start").click()
    return dialog, downloaders[-1], requested


# Yazılamayan klasör: paket İndirilenler'e kaydedilir, neden söylenir.
blocked = data / "dosya"
blocked.write_bytes(b"x")
dialog, loader, requested = start(blocked / "app")
assert loader.started[-1] == (portable, data / "downloads", True)
loader.finish()
assert language.tr("update.saved.not_writable") in shown(dialog)
assert not requested and not prepared
assert set(visible_buttons(dialog)) == keys(
    "update.close", "update.open_folder"
)
dialog.done(0)

# Hazırlık yüzdeyle gösterilir; Esc yalnız onu iptal eder.
dialog, loader, requested = start()
assert loader.started[-1] == (portable, data / "updates", False)
path = loader.finish()
forty = language.tr("update.percent").format(percent=40)
wait_until(lambda: forty in shown(dialog))
assert language.tr("update.preparing") in shown(dialog)
assert prepared[-1] == (path, app_root, "PDF-REME-v9.9.9-Portable")
QTest.keyClick(dialog, Qt.Key.Key_Escape)
wait_until(lambda: language.tr("update.start") in visible_buttons(dialog))
assert dialog.isVisible() and not requested

button(dialog, "update.start").click()
path = loader.finish()
proceed.set()
wait_until(lambda: requested)
assert requested == [(portable, path)]
dialog.done(0)

problem[:] = [NotEnoughSpace()]
dialog, loader, requested = start()
loader.finish()
wait_until(lambda: language.tr("update.error.space") in shown(dialog))
assert not requested
dialog.done(0)

# Hazırlanamayan paket İndirilenler'e taşınır.
problem[:] = [PackageRefused("x")]
dialog, loader, requested = start()
path = loader.finish()
failed = language.tr("update.saved.prepare_failed")
wait_until(lambda: failed in shown(dialog))
assert not requested and not path.exists()
button(dialog, "update.open_folder").click()
moved = Path(revealed[-1])
assert moved.parent == data / "downloads" and moved.read_bytes() == CONTENT

# Hazırlık sürerken kapatılan pencere kurulum istemez.
problem.clear()
proceed.clear()
dialog, loader, requested = start()
loader.finish()
spin()
dialog.done(0)
proceed.set()
spin(200)
assert not requested
window.close()
"""

STARTUP = r"""
window = Window()
flow = update_flow.UpdateFlow(window)
titles = []


def close_popup(dialog):
    titles.append(dialog.windowTitle())
    button(dialog, "update.later").click()


def start():
    flow.run_startup()
    spin()


def check_again(result=None):
    app_settings._settings().remove("updates/last_check")
    answers[0] = result or release(package())
    before = len(checks)
    start()
    assert len(checks) == before + 1


# Sorulmadan denetlenir, yeni sürüm penceresi açılır.
assert app_settings.auto_update_check()
on_modal(close_popup)
start()
spin(100)
assert len(checks) == 1
assert titles == [language.tr("update.title")]

# Aynı gün ikinci istek gitmez.
start()
assert len(checks) == 1

# "Daha sonra" denildikten sonra bu oturumda yeniden sorulmaz.
check_again()
assert QApplication.activeModalWidget() is None and len(titles) == 1

# Kapatılmış seçim korunur.
app_settings.set_auto_update_check(False)
app_settings._settings().remove("updates/last_check")
start()
assert len(checks) == 2
app_settings.set_auto_update_check(True)

# Hata ve bağlantısızlık sessizdir, zamanı saklamaz.
flow._prompted = False

for status in ("error", "offline"):
    check_again(UpdateResult(status))
    assert QApplication.activeModalWidget() is None
    assert app_settings.update_check_due(datetime.now(timezone.utc))

check_again(UpdateResult("up_to_date", "1.4.0"))
assert not app_settings.update_check_due(datetime.now(timezone.utc))
app_settings.set_skipped_update_version("9.9.9")
check_again()
assert QApplication.activeModalWidget() is None

# Başka bir pencere ya da süren iş varken beklenir.
app_settings.set_skipped_update_version("")
blocker = AppDialog(
    window.centralWidget(), title="a", body="b", confirm_text="c"
)
blocker.show()
check_again()
assert QApplication.activeModalWidget() is blocker
window.running = True
blocker.reject()
spin(1200)
assert QApplication.activeModalWidget() is None
on_modal(close_popup)
window.running = False
spin(1300)
assert len(titles) == 2

# Kapanışta bekleyen pencere açılmaz.
flow._prompted = False
window.running = True
check_again()
flow.shutdown()
window.running = False
spin(1300)
assert QApplication.activeModalWidget() is None

# Başarısız güncellemeden dönüş: yalnız bilgi verilir, denetim yapılmaz.
sys.argv.append("--update-failed")
flow = update_flow.UpdateFlow(window)
app_settings._settings().remove("updates/last_check")
before = len(checks)


def inform(dialog):
    titles.append(shown(dialog))
    button(dialog, "dialog.ok").click()


on_modal(inform)
start()
assert language.tr("update.failed_body") in titles[-1]
assert language.tr("update.failed_title") in titles[-1]
assert len(checks) == before
sys.argv.remove("--update-failed")

# Taşınabilir sürümün açılışı çalışma klasörünü arka planda siler;
# aynı program başka pencerede açıksa dokunmaz.
app_settings.set_auto_update_check(False)
update_flow.installation_kind = lambda: InstallationKind.PORTABLE
work = app_root / ".pdf-reme-update"
(work / "run").mkdir(parents=True)

update_flow.UpdateFlow(window, others_running=lambda path: True).run_startup()
spin(200)
assert work.exists()

update_flow.UpdateFlow(window, others_running=lambda path: False).run_startup()
wait_until(lambda: not work.exists())
"""

INSTALL = r"""
window = Window()
launched = []
refuse = []
others = [False]
setups = []


class FakeUpdater:
    def __init__(self, command, cwd):
        if refuse:
            raise OSError("reddedildi")
        self.installing = self.ended = self.released = False
        launched.append((command, cwd))
        setups.append(self)

    def is_installing(self):
        return self.installing

    def has_ended(self):
        return self.ended

    def release(self):
        self.released = True


def new_flow():
    return update_flow.UpdateFlow(
        window, launch=FakeUpdater, others_running=lambda path: others[0]
    )


flow = new_flow()


def start(dialog, content=CONTENT):
    button(dialog, "update.start").click()
    return downloaders[-1].finish(content)


def scenario(steps, *packages):
    on_modal(steps)
    flow.show_update(release(*(packages or (package(),))))
    spin()


def tampered(dialog):
    start(dialog, CONTENT[::-1])
    assert language.tr("update.error.verification") in shown(dialog)
    dialog.done(0)


scenario(tampered)
assert not launched


# Kurulum indirme biter bitmez başlatılır; izin reddedilince uygulama açık
# kalır ve paket yeniden indirilmez.
def declined(dialog):
    refuse.append(True)
    path = start(dialog)
    assert language.tr("update.ready.launch_failed") in shown(dialog)
    assert not launched
    refuse.clear()

    button(dialog, "update.install").click()
    command, cwd = launched[-1]
    assert command == [
        str(path),
        "/SILENT",
        "/SP-",
        "/NORESTART",
        "/APPUPDATE=1",
        "/LANG=turkish",
    ]
    assert cwd == path.parent
    spin(600)
    assert not window.closed
    assert language.tr("update.waiting_for_setup") in shown(dialog)
    assert not visible_buttons(dialog)

    # Beklerken Esc pencereyi kapatmaz, ikinci kurulum başlamaz.
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.isVisible()

    setups[-1].ended = True
    spin(600)
    assert dialog.isVisible() and not window.closed
    assert setups[-1].released
    assert language.tr("update.ready.setup_ended") in shown(dialog)

    button(dialog, "update.install").click()
    assert len(launched) == 2 and len(downloaders[-1].started) == 1
    setups[-1].ended = True
    spin(600)
    button(dialog, "update.later").click()


scenario(declined)
assert len(launched) == 2 and not window.closed and window.isVisible()
launched.clear()


# Süren iş, kaydedilmemiş değişiklik ya da ikinci pencere varken kurulmaz.
def blocked(dialog):
    window.running = True
    start(dialog)
    for clear, key in (
        (lambda: None, "update.ready.running_work"),
        (lambda: setattr(window, "running", False), "update.ready.unsaved"),
        (lambda: setattr(window, "unsaved", False), "update.ready.other_window"),
    ):
        clear()
        if key != "update.ready.running_work":
            button(dialog, "update.install").click()
        assert language.tr(key) in shown(dialog), key
        assert not launched
        if key == "update.ready.running_work":
            window.unsaved = True
            others[0] = True

    others[0] = False
    button(dialog, "update.install").click()
    assert len(launched) == 1 and len(downloaders[-1].started) == 1
    spin(600)
    assert not window.closed
    setups[-1].installing = True


scenario(blocked)
spin(600)
assert window.closed == 1
assert not setups[-1].released

# Taşınabilir sürüm: hazırlanan klasördeki yardımcı çalıştırılır.
window = Window()
flow = new_flow()
launched.clear()
update_dialog.prepare_update = lambda *arguments: None


def portable(dialog):
    start(dialog)
    wait_until(lambda: launched)
    assert launched == [
        (
            [
                str(app_root / ".pdf-reme-update" / "run" / "PDF-REME.exe"),
                "--apply-update",
            ],
            app_root,
        )
    ]
    assert language.tr("update.installing") in shown(dialog)
    assert not window.closed
    setups[-1].installing = True


scenario(portable, package(PORTABLE_NAME))
spin(600)
assert window.closed == 1

# Beklerken uygulama kapatılırsa izleme durur.
window = Window()
flow = new_flow()


def closed_while_waiting(dialog):
    start(dialog)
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

# Denetim sorulmadan açıktır; kapatmak saklanır.
assert page._auto_update_check.isChecked()
page._auto_update_check.click()
assert not app_settings.auto_update_check()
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

# Bağlantısızlık ile GitHub hatası ayrı anlatılır.
for status, key in (
    ("offline", "settings.update_offline"),
    ("error", "settings.update_error"),
):
    answers[0] = UpdateResult(status)
    page._check_button.click()
    spin()
    assert page._update_status.text() == language.tr(key)
    assert not page._download_button.isVisible()

# Elle denetim atlanan sürümü ve günlük sınırı saymaz.
checks.clear()
answers[0] = release(package())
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
assert titles == [language.tr("update.title")]
assert not opened
window.close()
"""


CHANNEL = r"""
from pdf_reme.presentation.pages import settings_page

preview = settings_page.SettingsPage()
preview.show()
assert not preview._prerelease_check.isVisible()
notice = language.tr("settings.preview_notice")
assert preview._prerelease_hint.text() == notice
assert language.tr("app.prerelease") in preview._version_label.text()

# Kararlı uygulama: ön sürümler yalnızca seçilirse bildirilir.
settings_page.APP_VERSION = "2.0.0"
page = settings_page.SettingsPage()
page.show()
assert language.tr("app.prerelease") not in page._version_label.text()
assert not app_settings.prerelease_updates()
assert page._prerelease_check.isVisible()
assert not page._prerelease_check.isChecked()
page._check_button.click()
spin()
assert page._download_button.isVisible()

# Seçim değişince önceki kanalın sonucu kaldırılır.
page._prerelease_check.click()
assert app_settings.prerelease_updates()
assert not page._download_button.isVisible()
assert not page._update_status.isVisible()
"""


@pytest.mark.parametrize(
    "scenario",
    [POPUP, PORTABLE, STARTUP, INSTALL, MAIN_WINDOW, CHANNEL],
    ids=["popup", "portable", "startup", "install", "main_window", "channel"],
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
