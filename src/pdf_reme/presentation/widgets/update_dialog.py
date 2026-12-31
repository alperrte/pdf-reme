"""Yeni sürüm bildirimi, paket indirme ve kuruluma geçiş penceresi."""

import logging
import time
from collections.abc import Callable
from enum import Enum
from functools import partial
from pathlib import Path

from PySide6.QtCore import QDate, QLocale, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.infrastructure.updates.package import (
    NotEnoughSpace,
    prepare_update,
)
from pdf_reme.infrastructure.updates.workspace import (
    is_writable,
    remove_work_folder,
)
from pdf_reme.presentation import app_settings, backend_gateway
from pdf_reme.presentation.app_info import APP_VERSION
from pdf_reme.presentation.backend_gateway import OperationError
from pdf_reme.presentation.document_format import (
    format_file_size,
    localize_number,
)
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.release_notes import short_notes, version_text
from pdf_reme.presentation.runtime_paths import (
    application_root,
    downloads_dir,
    updates_dir,
)
from pdf_reme.presentation.stylesheet import scaled_text
from pdf_reme.presentation.transfer_rate import TransferRate
from pdf_reme.presentation.update_checker import (
    PackageError,
    UpdatePackage,
    UpdateResult,
)
from pdf_reme.presentation.update_downloader import (
    DownloadError,
    UpdateDownloader,
    move_to_folder,
)
from pdf_reme.presentation.widgets.app_dialog import AppDialog, CardDialog
from pdf_reme.presentation.widgets.task_runner import (
    SHUTDOWN_WAIT_MS,
    TaskRunner,
    call_in_background,
)
from pdf_reme.shared.app_identity import PREVIEW, identity_for

logger = logging.getLogger(__name__)

_DIALOG_WIDTH = 500
_CARD_PADDING = 28
_LOGO_SIZE = 48
_LOGO_PATH = (
    Path(__file__).resolve().parents[2] / "resources" / "images" / "icon.png"
)
_NOTES_MAX_HEIGHT = 200
_NOTES_SCROLLBAR_ROOM = 10
_BYTES_PER_MB = 1024 * 1024
# İndirme metinleri bundan sık yeniden yazılmaz.
_PAINT_SECONDS = 0.25
_SECONDS_PER_MINUTE = 60
_DATE_LOCALES = {
    "tr": QLocale.Language.Turkish,
    "en": QLocale.Language.English,
}


class _State(Enum):
    AVAILABLE = "available"
    DOWNLOADING = "downloading"
    WORKING = "working"
    ERROR = "error"
    READY = "ready"


def _label(object_name: str, text: str = "") -> QLabel:
    label = QLabel()
    label.setObjectName(object_name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setText(text)

    return label


def _button(object_name: str, text: str, callback) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(object_name)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(lambda: callback())

    return button


def _secondary_button(text: str, callback) -> QPushButton:
    return _button("appDialogCancelButton", text, callback)


def _primary_button(text: str, callback) -> QPushButton:
    button = _button("appDialogConfirmButton", text, callback)
    button.setProperty("variant", "primary")

    return button


def _cancel_button(text: str, callback) -> QPushButton:
    button = _secondary_button(text, callback)
    # Enter süren işi yanlışlıkla kesmesin.
    button.setAutoDefault(False)

    return button


def _progress_bar() -> QProgressBar:
    bar = QProgressBar()
    bar.setObjectName("busyProgress")
    bar.setTextVisible(False)

    return bar


def _link_row(*links: QPushButton) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(12)
    row.addStretch(1)

    for link in links:
        row.addWidget(link)

    row.addStretch(1)

    return row


def _button_row(*buttons: QPushButton) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(10)

    for button in buttons:
        row.addWidget(button, 1)

    return row


class UpdateDialog(CardDialog):
    """İndirme ve hazırlık pencerede yapılır, kurulum `install_requested` ile
    istenir. Sonraya bırakmak (Esc) hiçbir şey saklamaz."""

    # (UpdatePackage, doğrulanmış dosyanın yolu)
    install_requested = Signal(object, object)

    def __init__(
        self,
        parent: QWidget | None,
        result: UpdateResult,
        *,
        downloader: UpdateDownloader | None = None,
        current_version: str = APP_VERSION,
        app_root: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(parent, scaled_text(_DIALOG_WIDTH))

        self._result = result
        self._language = get_language_manager().current_language
        self._tr = get_language_manager().tr
        self._app_root = app_root or application_root()
        self._clock = clock
        self._package: UpdatePackage | None = None
        self._package_path: Path | None = None
        # Paket yalnızca İndirilenler'e kaydedilecekse sonda gösterilen ileti.
        self._saved_message: str | None = None
        self._cancel_requested = False
        self._locked = False
        self._closed = False
        # Geliştirme kopyasında iki paket sunulur, hiçbiri kurulmaz.
        self._offers_choice = len(result.packages) > 1

        self._downloader = downloader or UpdateDownloader(self)
        self._downloader.progressed.connect(self._on_progress)
        self._downloader.succeeded.connect(self._on_downloaded)
        self._downloader.failed.connect(self.show_error)

        self._runner = TaskRunner(self)
        self._runner.progressed.connect(self._on_prepare_progress)
        self._runner.succeeded.connect(self._on_prepared)
        self._runner.errored.connect(self._on_prepare_failed)
        self._runner.cancelled.connect(self._show_available)

        layout = QVBoxLayout(self._card)
        layout.setContentsMargins(
            _CARD_PADDING, _CARD_PADDING, _CARD_PADDING, 24
        )
        layout.setSpacing(0)
        layout.addLayout(self._build_header(current_version))

        # Her durumun düğmeleriyle ayrı paneli; yalnız biri görünür.
        self._panels = {
            _State.AVAILABLE: self._build_available(),
            _State.DOWNLOADING: self._build_downloading(),
            _State.WORKING: self._build_working(),
            _State.ERROR: self._build_error(),
            _State.READY: self._build_ready(),
        }

        for panel in self._panels.values():
            layout.addWidget(panel)

        self._show_available()
        self._cover_parent()

    @property
    def is_closed(self) -> bool:
        return self._closed

    # ------------------------------------------------------------------
    # Arayüz
    # ------------------------------------------------------------------

    def _build_header(self, current_version: str) -> QHBoxLayout:
        title = self._tr("update.title")
        self.setWindowTitle(title)

        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(str(_LOGO_PATH)).scaled(
            round(_LOGO_SIZE * ratio),
            round(_LOGO_SIZE * ratio),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pixmap.setDevicePixelRatio(ratio)

        logo = QLabel()
        logo.setPixmap(pixmap)
        logo.setFixedSize(_LOGO_SIZE, _LOGO_SIZE)

        text = QVBoxLayout()
        text.setSpacing(4)
        text.addStretch(1)
        text.addWidget(_label("appDialogTitle", title))
        text.addWidget(
            _label("updateDialogMeta", self._meta(current_version))
        )
        text.addStretch(1)

        header = QHBoxLayout()
        header.setSpacing(14)
        header.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
        header.addLayout(text, 1)

        return header

    def _meta(self, current_version: str) -> str:
        lines = [
            self._tr("update.version_change").format(
                current=version_text(current_version, self._tr),
                latest=version_text(self._result.version, self._tr),
            )
        ]
        details = []

        if self._result.published is not None:
            day = self._result.published.astimezone().date()
            locale = QLocale(_DATE_LOCALES.get(self._language, "en"))
            details.append(
                locale.toString(
                    QDate(day.year, day.month, day.day), "d MMMM yyyy"
                )
            )

        if len(self._result.packages) == 1:
            details.append(format_file_size(self._result.packages[0].size))

        if details:
            lines.append("  ·  ".join(details))

        return "\n".join(lines)

    def _panel(self) -> tuple[QWidget, QVBoxLayout]:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 18, 0, 0)
        layout.setSpacing(0)

        return panel, layout

    def _build_notes(self) -> QScrollArea | None:
        lines = short_notes(self._result.notes, self._language)

        if not lines:
            return None

        container = QWidget()
        container.setObjectName("appDialogItemsContainer")
        rows = QVBoxLayout(container)
        rows.setContentsMargins(0, 0, _NOTES_SCROLLBAR_ROOM, 0)
        rows.setSpacing(6)

        for line in lines:
            bullet = _label("appDialogBody", "•")
            text = _label("appDialogBody", line)

            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(bullet, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(text, 1)
            rows.addLayout(row)

            # Yükseklik stil sayfasındaki yazı boyutuyla hesaplansın.
            bullet.ensurePolished()
            text.ensurePolished()

        scroll = QScrollArea()
        scroll.setObjectName("appDialogItemsScroll")
        scroll.setAccessibleName(self._tr("update.notes"))
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setWidget(container)

        # Kart genişliğinden iç boşluklar ve 1 px kenarlık düşülür.
        height = rows.heightForWidth(
            scaled_text(_DIALOG_WIDTH) - 2 * _CARD_PADDING - 2
        )
        scroll.setFixedHeight(min(height, _NOTES_MAX_HEIGHT))

        if height <= _NOTES_MAX_HEIGHT:
            scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        return scroll

    def _build_available(self) -> QWidget:
        panel, layout = self._panel()
        notes = self._build_notes()

        if notes is not None:
            layout.addWidget(notes)
            layout.addSpacing(20)

        if self._result.side_by_side:
            layout.addWidget(
                _label("appDialogBody", self._side_by_side_notice())
            )
            layout.addSpacing(16)

        later = _secondary_button(self._tr("update.later"), self.reject)

        if self._offers_choice:
            setup, portable = self._result.packages
            self._available_button = _primary_button(
                self._tr("update.download_setup"), partial(self._start, setup)
            )
            buttons = (
                later,
                _secondary_button(
                    self._tr("update.download_portable"),
                    partial(self._start, portable),
                ),
                self._available_button,
            )
            layout.addWidget(
                _label("appDialogBody", self._tr("update.source_notice"))
            )
            layout.addSpacing(16)
        else:
            # Ayrı kurulan sürüm yalnızca indirilir; kurulumu kullanıcı açar.
            key = (
                "update.download"
                if self._result.side_by_side
                else "update.start"
            )
            self._available_button = _primary_button(
                self._tr(key), self._update
            )
            buttons = (later, self._available_button)

        layout.addLayout(_button_row(*buttons))
        layout.addSpacing(10)
        layout.addLayout(
            _link_row(
                _button(
                    "updateDialogLink", self._tr("update.skip"), self._skip
                ),
                _button(
                    "updateDialogLink",
                    self._tr("update.view_notes"),
                    self._open_release_page,
                ),
            )
        )

        return panel

    def _side_by_side_notice(self) -> str:
        target = identity_for(self._result.version)
        edition = "preview" if target == PREVIEW else "stable"

        return self._tr(f"update.side_by_side.{edition}")

    def _build_downloading(self) -> QWidget:
        panel, layout = self._panel()

        self._progress = _progress_bar()
        self._progress.setAccessibleName(self._tr("update.downloading"))

        self._amount = _label("appDialogBody")
        self._percent = _label("appDialogBody")
        self._percent.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._speed = _label("updateDialogMeta")

        figures = QHBoxLayout()
        figures.addWidget(self._amount, 1)
        figures.addWidget(self._percent, 1)

        self._cancel_button = _cancel_button(
            self._tr("update.cancel"), self._cancel_download
        )

        layout.addWidget(self._progress)
        layout.addSpacing(8)
        layout.addLayout(figures)
        layout.addSpacing(4)
        layout.addWidget(self._speed)
        layout.addSpacing(20)
        layout.addWidget(self._cancel_button)

        return panel

    def _build_working(self) -> QWidget:
        panel, layout = self._panel()

        self._working_bar = _progress_bar()
        self._working_label = _label("appDialogBody")
        self._working_percent = _label("appDialogBody")
        self._working_percent.setAlignment(Qt.AlignmentFlag.AlignRight)

        figures = QHBoxLayout()
        figures.addWidget(self._working_label, 1)
        figures.addWidget(self._working_percent)

        self._prepare_cancel = _cancel_button(
            self._tr("update.cancel"), self._cancel_prepare
        )

        layout.addWidget(self._working_bar)
        layout.addSpacing(8)
        layout.addLayout(figures)
        layout.addSpacing(20)
        layout.addWidget(self._prepare_cancel)

        return panel

    def _build_error(self) -> QWidget:
        panel, layout = self._panel()

        self._error_label = _label("appDialogBody")
        self._error_later = _secondary_button(
            self._tr("update.later"), self.reject
        )
        self._retry_button = _primary_button(
            self._tr("update.retry"), lambda: self._start(self._package)
        )

        layout.addWidget(self._error_label)
        layout.addSpacing(20)
        layout.addLayout(
            _button_row(self._error_later, self._retry_button)
        )
        layout.addSpacing(10)
        layout.addLayout(
            _link_row(
                _button(
                    "updateDialogLink",
                    self._tr("update.manual_download"),
                    self._open_release_page,
                )
            )
        )

        return panel

    def _build_ready(self) -> QWidget:
        panel, layout = self._panel()

        self._ready_label = _label("appDialogBody")
        self._ready_close_button = _secondary_button("", self.reject)
        self._install_button = _primary_button(
            self._tr("update.install"), self._request_install
        )
        self._folder_button = _primary_button(
            self._tr("update.open_folder"), self._open_folder
        )

        layout.addWidget(self._ready_label)
        layout.addSpacing(20)
        layout.addLayout(
            _button_row(
                self._ready_close_button,
                self._install_button,
                self._folder_button,
            )
        )

        return panel

    def _set_state(
        self, state: _State, button: QPushButton | None = None
    ) -> None:
        for key, panel in self._panels.items():
            panel.setVisible(key is state)

        if button is None:
            return

        if button.autoDefault():
            button.setDefault(True)

        button.setFocus()

    # ------------------------------------------------------------------
    # Durumlar
    # ------------------------------------------------------------------

    def _show_available(self) -> None:
        self._set_state(_State.AVAILABLE, self._available_button)

    def _show_working(self, key: str, *, cancellable: bool = False) -> None:
        text = self._tr(key)

        self._working_label.setText(text)
        self._working_bar.setAccessibleName(text)
        # Yüzde gelene kadar belirsiz çubuk.
        self._working_bar.setRange(0, 0)
        self._working_percent.clear()
        self._prepare_cancel.setVisible(cancellable)
        self._prepare_cancel.setEnabled(True)
        self._set_state(
            _State.WORKING, self._prepare_cancel if cancellable else None
        )

    def show_launched(self, key: str) -> None:
        """Güncelleyici başlatıldı; sonucu belli olana kadar pencere kapanmaz."""
        self._locked = True
        self._show_working(key)

    def show_error(self, error: DownloadError | PackageError) -> None:
        self._locked = False
        # Paketi olmayan yayında yeniden denemek bir şey değiştirmez.
        retryable = isinstance(error, DownloadError)

        self._error_label.setText(self._tr(f"update.error.{error.value}"))
        self._retry_button.setVisible(retryable)
        self._set_state(
            _State.ERROR,
            self._retry_button if retryable else self._error_later,
        )

    def show_ready(self, key: str, *, opens_folder: bool = False) -> None:
        self._locked = False

        self._ready_label.setText(self._tr(key))
        self._ready_close_button.setText(
            self._tr("update.close" if opens_folder else "update.later")
        )
        self._install_button.setVisible(not opens_folder)
        self._folder_button.setVisible(opens_folder)
        self._set_state(
            _State.READY,
            self._folder_button if opens_folder else self._install_button,
        )

    # ------------------------------------------------------------------
    # Eylemler
    # ------------------------------------------------------------------

    def _open_release_page(self) -> None:
        QDesktopServices.openUrl(QUrl(self._result.url))

    def _skip(self) -> None:
        app_settings.set_skipped_update_version(self._result.version)
        self.reject()

    def _update(self) -> None:
        if self._result.packages:
            self._start(self._result.packages[0])
        else:
            self.show_error(self._result.package_error)

    def _start(self, package: UpdatePackage) -> None:
        self._package = package
        self._saved_message = None

        if self._offers_choice:
            self._saved_message = "update.saved.source"
        # Sessiz kurulum ya da yerinde takas diğer kimliğin üzerine yazamaz.
        elif self._result.side_by_side:
            self._saved_message = "update.saved.side_by_side"
        elif not package.is_setup and not call_in_background(
            is_writable, self._app_root
        ):
            self._saved_message = "update.saved.not_writable"

        # Beklerken uygulama kapatılmış olabilir.
        if not self._closed:
            self._download()

    def _download(self) -> None:
        saves_only = self._saved_message is not None

        self._rate = TransferRate(self._clock)
        self._painted_at: float | None = None
        self._progress.setRange(0, self._package.size)
        self._on_progress(0)
        self._set_state(_State.DOWNLOADING, self._cancel_button)
        self._downloader.start(
            self._package,
            downloads_dir() if saves_only else updates_dir(),
            keep_existing=saves_only,
        )

    def _cancel_download(self) -> None:
        self._downloader.cancel()
        self._show_available()

    def _on_progress(self, received: int) -> None:
        total = self._package.size
        now = self._clock()

        self._rate.add(received)
        self._progress.setValue(received)

        if (
            self._painted_at is not None
            and now - self._painted_at < _PAINT_SECONDS
            and received < total
        ):
            return

        self._painted_at = now
        done = localize_number(f"{received / _BYTES_PER_MB:.1f}")

        self._amount.setText(f"{done} / {format_file_size(total)}")
        self._percent.setText(self._percent_text(received * 100 // total))
        # Boş satır da yerini korusun; ölçüm gelince pencere zıplamasın.
        self._speed.setText(self._speed_text(total) or " ")

    def _percent_text(self, percent: int) -> str:
        return self._tr("update.percent").format(percent=percent)

    def _speed_text(self, total: int) -> str:
        speed = self._rate.bytes_per_second()

        if speed is None:
            return ""

        parts = [
            self._tr("update.speed").format(
                speed=format_file_size(int(speed))
            )
        ]
        seconds = self._rate.seconds_left(total)

        if seconds is not None:
            if seconds < _SECONDS_PER_MINUTE:
                key, count = "update.remaining_seconds", round(seconds)
            else:
                key = "update.remaining_minutes"
                count = round(seconds / _SECONDS_PER_MINUTE)

            parts.append(self._tr(key).format(count=max(count, 1)))

        return "  ·  ".join(parts)

    def _on_downloaded(self, path: Path) -> None:
        self._package_path = path

        if self._saved_message is not None:
            self.show_ready(self._saved_message, opens_folder=True)
        elif self._package.is_setup:
            self._request_install()
        else:
            self._prepare()

    def _prepare(self) -> None:
        self._cancel_requested = False
        self._show_working("update.preparing", cancellable=True)
        self._runner.run(
            partial(
                prepare_update,
                self._package_path,
                self._app_root,
                Path(self._package.name).stem,
            ),
            progress=True,
            cancellable=True,
        )

    def _cancel_prepare(self) -> None:
        self._cancel_requested = True
        self._prepare_cancel.setEnabled(False)
        self._runner.cancel()

    def _on_prepare_progress(self, percent: int, _text: str) -> None:
        self._working_bar.setRange(0, 100)
        self._working_bar.setValue(percent)
        self._working_percent.setText(self._percent_text(percent))

    def _on_prepared(self, _result: object) -> None:
        # İptal, hazırlık biterken gelmiş olabilir.
        if self._cancel_requested:
            call_in_background(remove_work_folder, self._app_root)
            self._show_available()
        else:
            self._request_install()

    def _on_prepare_failed(self, error: Exception) -> None:
        if isinstance(error, NotEnoughSpace):
            self.show_error(DownloadError.NO_SPACE)
            return

        logger.warning("Güncelleme hazırlanamadı", exc_info=error)

        try:
            self._package_path = call_in_background(
                move_to_folder, self._package_path, downloads_dir()
            )

        except OSError:
            self.show_error(DownloadError.WRITE)
            return

        self.show_ready("update.saved.prepare_failed", opens_folder=True)

    def _request_install(self) -> None:
        self._show_working("update.verifying")
        self.install_requested.emit(self._package, self._package_path)

    def _open_folder(self) -> None:
        try:
            backend_gateway.reveal_in_folder(str(self._package_path))

        except OperationError:
            AppDialog.inform(
                self,
                title=self._tr("op.error.reveal_failed_title"),
                body=self._tr("op.error.reveal_failed"),
                variant="danger",
            )
            return

        self.accept()

    # ------------------------------------------------------------------
    # Kapanma
    # ------------------------------------------------------------------

    def reject(self) -> None:
        if self._locked:
            return

        # İndirme ya da hazırlık sürerken Esc önce yalnız onu iptal eder.
        if self._downloader.is_running:
            self._cancel_download()
            return

        if self._runner.is_running:
            self._cancel_prepare()
            return

        super().reject()

    def done(self, result: int) -> None:
        self._closed = True
        self._downloader.cancel()
        self._runner.stop(SHUTDOWN_WAIT_MS)
        super().done(result)

    def mousePressEvent(self, event) -> None:
        # Kartın dışına yanlışlıkla tıklamak süren işi kesmesin.
        if not (self._downloader.is_running or self._runner.is_running):
            super().mousePressEvent(event)
