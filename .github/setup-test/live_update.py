"""1.3.9 gibi davranan gerçek pencere: gerçek GitHub denetimi, indirme, doğrulama, kurulumun başlaması."""
import time
from pathlib import Path

from pdf_reme.presentation import app_info

app_info.APP_VERSION = "1.3.9"

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from pdf_reme import __main__ as application
from pdf_reme.presentation import update_checker, update_flow
from pdf_reme.presentation.runtime_paths import InstallationKind
from pdf_reme.presentation.widgets.update_dialog import (
    UpdateDialog,
    _State,
)

SHOTS = Path("shots")
SHOTS.mkdir(exist_ok=True)
seen: list[str] = []
started = time.monotonic()


def installed() -> InstallationKind:
    return InstallationKind.INSTALLED


update_checker.installation_kind = installed
update_flow.installation_kind = installed


def note(step: str) -> bool:
    if step in seen:
        return False
    seen.append(step)
    print(f"{time.monotonic() - started:6.1f} sn {step}", flush=True)
    return True


def shot(name: str) -> None:
    QApplication.primaryScreen().grabWindow(0).save(str(SHOTS / f"{name}.png"))


def drive() -> None:
    if time.monotonic() - started > 420:
        shot("canli-zaman-asimi")
        raise SystemExit("zaman aşımı")
    dialog = QApplication.activeModalWidget()
    if dialog is None:
        return
    if not isinstance(dialog, UpdateDialog):
        if note("ilk açılış sorusu"):
            QTimer.singleShot(1500, lambda: (shot("canli-soru"), dialog.accept_keep()))
        return
    if dialog._panels[_State.AVAILABLE].isVisible() and note("güncelleme penceresi"):
        QTimer.singleShot(
            1500,
            lambda: (shot("canli-pencere"), dialog._primary[_State.AVAILABLE].click()),
        )
    elif dialog._panels[_State.DOWNLOADING].isVisible() and note("indiriliyor"):
        QTimer.singleShot(700, lambda: shot("canli-indirme"))
    elif dialog._panels[_State.ERROR].isVisible() and note("HATA"):
        print(dialog._error_label.text(), flush=True)
        shot("canli-hata")
        QApplication.exit(3)
    elif dialog._waiting_for_setup:
        if note("kurulum bekleniyor"):
            QTimer.singleShot(8000, lambda: (shot("canli-bekleme"), QApplication.exit(0)))
    elif dialog._panels[_State.READY].isVisible() and note("doğrulandı"):
        print(dialog._package_path, dialog._package_path.stat().st_size, flush=True)
        QTimer.singleShot(
            1000,
            lambda: (shot("canli-hazir"), dialog._primary[_State.READY].click()),
        )


def keep(dialog) -> None:
    from PySide6.QtWidgets import QPushButton

    from pdf_reme.presentation.i18n import get_language_manager

    text = get_language_manager().tr("update.notice_keep")
    next(b for b in dialog.findChildren(QPushButton) if b.text() == text).click()


from pdf_reme.presentation.widgets.app_dialog import AppDialog

AppDialog.accept_keep = keep

begin = application.Startup.begin


def begin_and_drive(self) -> None:
    begin(self)
    self._driver = QTimer(self)
    self._driver.timeout.connect(drive)
    self._driver.start(200)


application.Startup.begin = begin_and_drive
code = application.main()
print("çıkış kodu", code, seen, flush=True)
assert code == 0
assert seen[:4] == ["ilk açılış sorusu", "güncelleme penceresi", "indiriliyor", "doğrulandı"], seen
