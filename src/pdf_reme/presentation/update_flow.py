"""Açılıştaki güncelleme denetiminden kurulumu başlatmaya kadar olan akış."""

import logging
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow

from pdf_reme.infrastructure.filesystem.file_hash import calculate_sha256
from pdf_reme.presentation import app_settings
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.runtime_paths import (
    InstallationKind,
    installation_kind,
    updates_dir,
)
from pdf_reme.presentation.update_checker import (
    STATUS_ERROR,
    STATUS_UPDATE_AVAILABLE,
    UpdateChecker,
    UpdatePackage,
    UpdateResult,
)
from pdf_reme.presentation.update_downloader import (
    DownloadError,
    remove_leftover_downloads,
)
from pdf_reme.presentation.update_installer import SetupRun
from pdf_reme.presentation.widgets.app_dialog import AppDialog
from pdf_reme.presentation.widgets.task_runner import call_in_background
from pdf_reme.presentation.widgets.update_dialog import UpdateDialog

logger = logging.getLogger(__name__)

_IDLE_RETRY_MS = 1000
_SETUP_POLL_MS = 250
_KEEP_ACTION = "keep"
_OFF_ACTION = "off"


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

    # İlk açılış sorusu yanıtlandı; Ayarlar'daki kutu güncellensin.
    auto_check_chosen = Signal()

    def __init__(
        self,
        window: QMainWindow,
        *,
        launch: Callable[[Path], SetupRun] = SetupRun,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._launch = launch
        self._closed = False
        self._prompted = False
        self._dialog: QDialog | None = None
        self._pending: Callable[[], None] | None = None

        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.setInterval(_IDLE_RETRY_MS)
        self._idle_timer.timeout.connect(self._run_when_idle)

        self._setup: SetupRun | None = None
        self._setup_timer = QTimer(self)
        self._setup_timer.setInterval(_SETUP_POLL_MS)
        self._setup_timer.timeout.connect(self._watch_setup)

        self._checker = UpdateChecker(self)
        self._checker.finished.connect(self._on_checked)

    def run_startup(self) -> None:
        if self._closed:
            return

        if installation_kind() is not InstallationKind.SOURCE:
            remove_leftover_downloads(updates_dir())

        if app_settings.auto_update_check_chosen():
            self._check_if_due()
        else:
            self._when_idle(self._ask_first_run)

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
            lambda path: self._install(dialog, result.package, path)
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

    def _ask_first_run(self) -> None:
        # Beklerken Ayarlar'dan seçim yapılmış olabilir.
        if not app_settings.auto_update_check_chosen():
            tr = get_language_manager().tr
            dialog = AppDialog(
                self._window.centralWidget(),
                title=tr("update.notice_title"),
                body=tr("update.notice_body"),
                confirm_text=tr("update.notice_keep"),
                cancel_text=tr("update.notice_off"),
                variant="info",
                icon_name="fa5s.sync-alt",
                confirm_action=_KEEP_ACTION,
                cancel_action=_OFF_ACTION,
            )
            self._exec(dialog)

            # Esc: hiçbir şey saklanmaz, bu oturumda istek gitmez.
            if dialog.chosen_action is None:
                return

            app_settings.set_auto_update_check(
                dialog.chosen_action == _KEEP_ACTION
            )
            self.auto_check_chosen.emit()

        self._check_if_due()

    def _check_if_due(self) -> None:
        if app_settings.auto_update_check() and app_settings.update_check_due(
            datetime.now(timezone.utc)
        ):
            self._checker.check()

    def _on_checked(self, result: UpdateResult) -> None:
        if result.status == STATUS_ERROR:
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

    def _install(
        self,
        dialog: UpdateDialog,
        package: UpdatePackage,
        path: Path,
    ) -> None:
        tr = get_language_manager().tr

        if (
            self._window.has_running_work()
            or self._window.has_unsaved_changes()
        ) and not AppDialog.ask(
            dialog,
            title=tr("update.busy_title"),
            body=tr("update.busy_body"),
            confirm_text=tr("update.busy_continue"),
            cancel_text=tr("update.busy_back"),
            variant="danger",
            icon_name="fa5s.exclamation",
        ):
            return

        if not _is_intact(path, package):
            dialog.show_error(DownloadError.VERIFICATION)
            return

        # Özet alınırken pencere kapatılmış olabilir.
        if self._closed:
            return

        # SHA-256 dosyanın bozulmadan geldiğini gösterir, kimin yayınladığını
        # değil (kurulum dosyası kod imzalı değil); kaynağa güven HTTPS'e ve
        # sabit depo adresine dayanır.
        try:
            self._setup = self._launch(path)

        except OSError:
            logger.warning("Kurulum başlatılamadı", exc_info=True)
            dialog.show_launch_failed()
            return

        dialog.set_waiting_for_setup(True)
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
            self._dialog.show_setup_ended()
