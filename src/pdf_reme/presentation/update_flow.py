"""Açılıştaki güncelleme denetiminden kurulumu başlatmaya kadar olan akış."""

import logging
import sys
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow

from pdf_reme.infrastructure.filesystem.file_hash import calculate_sha256
from pdf_reme.infrastructure.updates.system import other_instances_running
from pdf_reme.infrastructure.updates.workspace import (
    APPLY_ARGUMENT,
    FAILED_ARGUMENT,
    clean_leftovers,
    helper_executable,
)
from pdf_reme.presentation import app_settings
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.runtime_paths import (
    InstallationKind,
    application_root,
    installation_kind,
    updates_dir,
)
from pdf_reme.presentation.update_checker import (
    STATUS_ERROR,
    STATUS_OFFLINE,
    STATUS_UPDATE_AVAILABLE,
    UpdateChecker,
    UpdatePackage,
    UpdateResult,
)
from pdf_reme.presentation.update_downloader import (
    DownloadError,
    remove_leftover_downloads,
)
from pdf_reme.presentation.update_installer import (
    UpdaterRun,
    setup_command,
)
from pdf_reme.presentation.widgets.app_dialog import AppDialog
from pdf_reme.presentation.widgets.task_runner import call_in_background
from pdf_reme.presentation.widgets.update_dialog import UpdateDialog

logger = logging.getLogger(__name__)

_IDLE_RETRY_MS = 1000
_SETUP_POLL_MS = 250


def _is_intact(path: Path, package: UpdatePackage) -> bool:
    try:
        return (
            path.stat().st_size == package.size
            and call_in_background(calculate_sha256, path) == package.sha256
        )

    except OSError:
        return False


class UpdateFlow(QObject):
    """Ana pencerenin güncelleme davranışı.

    Pencereden `centralWidget()`, `close()`, `has_running_work()` ve
    `has_unsaved_changes()` kullanılır.
    """

    def __init__(
        self,
        window: QMainWindow,
        *,
        launch: Callable[[list[str], Path], UpdaterRun] = UpdaterRun,
        others_running: Callable[[Path], bool] = other_instances_running,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._launch = launch
        self._others_running = others_running
        self._closed = False
        self._prompted = False
        self._dialog: QDialog | None = None
        self._pending: Callable[[], None] | None = None

        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.setInterval(_IDLE_RETRY_MS)
        self._idle_timer.timeout.connect(self._run_when_idle)

        self._setup: UpdaterRun | None = None
        self._setup_timer = QTimer(self)
        self._setup_timer.setInterval(_SETUP_POLL_MS)
        self._setup_timer.timeout.connect(self._watch_setup)

        self._checker = UpdateChecker(self)
        self._checker.finished.connect(self._on_checked)

    def run_startup(self) -> None:
        if self._closed:
            return

        kind = installation_kind()

        if kind is not InstallationKind.SOURCE:
            remove_leftover_downloads(updates_dir())

        if FAILED_ARGUMENT in sys.argv:
            # Az önce başarısız olan güncelleme bu oturumda yeniden sunulmaz.
            self._prompted = True
            self._when_idle(self._report_failed_update)
            return

        # Başka bir pencere o sırada güncelleme hazırlıyor olabilir.
        if kind is InstallationKind.PORTABLE and not self._others_running(
            Path(sys.executable)
        ):
            threading.Thread(
                target=clean_leftovers,
                args=(application_root(),),
                daemon=True,
            ).start()

        self._check_if_due()

    def shutdown(self) -> None:
        self._closed = True
        self._idle_timer.stop()
        self._setup_timer.stop()
        self._checker.abort()

        if self._dialog is not None:
            self._dialog.done(QDialog.DialogCode.Rejected)

    def show_update(self, result: UpdateResult) -> None:
        if self._closed:
            return

        self._prompted = True
        dialog = UpdateDialog(self._window.centralWidget(), result)
        dialog.install_requested.connect(
            lambda package, path: self._install(dialog, package, path)
        )
        self._exec(dialog)

    def _exec(self, dialog: QDialog) -> None:
        self._dialog = dialog
        dialog.exec()
        self._dialog = None
        dialog.deleteLater()

    def _when_idle(self, action: Callable[[], None]) -> None:
        """Başka bir pencere ya da süren iş bitince `action` çalışır."""
        self._pending = action
        self._run_when_idle()

    def _run_when_idle(self) -> None:
        if (
            QApplication.activeModalWidget() is not None
            or self._window.has_running_work()
        ):
            self._idle_timer.start()
            return

        self._pending()

    def _report_failed_update(self) -> None:
        tr = get_language_manager().tr
        AppDialog.inform(
            self._window.centralWidget(),
            title=tr("update.failed_title"),
            body=tr("update.failed_body"),
        )

    def _check_if_due(self) -> None:
        if app_settings.auto_update_check() and app_settings.update_check_due(
            datetime.now(timezone.utc)
        ):
            self._checker.check()

    def _on_checked(self, result: UpdateResult) -> None:
        if result.status in (STATUS_ERROR, STATUS_OFFLINE):
            return

        app_settings.record_update_check(datetime.now(timezone.utc))

        if (
            result.status == STATUS_UPDATE_AVAILABLE
            and result.version != app_settings.skipped_update_version()
        ):
            self._when_idle(lambda: self._prompt(result))

    def _prompt(self, result: UpdateResult) -> None:
        # Pencere beklerken Ayarlar'dan açıldıysa ikinci kez gösterilmez.
        if not self._prompted:
            self.show_update(result)

    def _blocker(self) -> str | None:
        """Kurulumu engelleyen durumun ileti anahtarı."""
        if self._window.has_running_work():
            return "update.ready.running_work"

        if self._window.has_unsaved_changes():
            return "update.ready.unsaved"

        # Diğer pencerenin açık dosyaları değiştirilemez.
        if self._others_running(Path(sys.executable)):
            return "update.ready.other_window"

        return None

    def _install(
        self,
        dialog: UpdateDialog,
        package: UpdatePackage,
        path: Path,
    ) -> None:
        blocker = self._blocker()

        if blocker is not None:
            dialog.show_ready(blocker)
            return

        intact = _is_intact(path, package)

        # Özet alınırken pencere kapatılmış olabilir.
        if dialog.is_closed:
            return

        if not intact:
            dialog.show_error(DownloadError.VERIFICATION)
            return

        # SHA-256 dosyanın bozulmadan geldiğini gösterir, kimin yayınladığını
        # değil (kurulum dosyası kod imzalı değil); kaynağa güven HTTPS'e ve
        # sabit depo adresine dayanır.
        if package.is_setup:
            command = setup_command(
                path, get_language_manager().current_language
            )
            folder = path.parent
        else:
            folder = application_root()
            command = [str(helper_executable(folder)), APPLY_ARGUMENT]

        try:
            self._setup = self._launch(command, folder)

        except OSError:
            logger.warning("Güncelleyici başlatılamadı", exc_info=True)
            dialog.show_ready("update.ready.launch_failed")
            return

        dialog.show_launched(
            "update.waiting_for_setup"
            if package.is_setup
            else "update.installing"
        )
        self._setup_timer.start()

    def _watch_setup(self) -> None:
        """Uygulama ancak kurulum gerçekten başlayınca kapanır."""
        if self._setup.is_installing():
            self._setup_timer.stop()
            self._dialog.accept()
            # Pencere olağan yoldan kapanır; sayfalar işlerini toparlar.
            QTimer.singleShot(0, self._window.close)

        elif self._setup.has_ended():
            self._setup_timer.stop()
            self._setup.release()
            self._dialog.show_ready("update.ready.setup_ended")
