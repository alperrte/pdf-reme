"""Yeni sürüm bildirimi, paket indirme ve kuruluma geçiş penceresi."""

from enum import Enum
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

from pdf_reme.presentation import app_settings, backend_gateway
from pdf_reme.presentation.app_info import APP_VERSION
from pdf_reme.presentation.backend_gateway import OperationError
from pdf_reme.presentation.document_format import (
    format_file_size,
    localize_number,
)
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.release_notes import short_notes
from pdf_reme.presentation.runtime_paths import downloads_dir, updates_dir
from pdf_reme.presentation.stylesheet import scaled_text
from pdf_reme.presentation.update_checker import UpdateResult
from pdf_reme.presentation.update_downloader import (
    DownloadError,
    UpdateDownloader,
)
from pdf_reme.presentation.widgets.app_dialog import AppDialog, CardDialog

_DIALOG_WIDTH = 500
_CARD_PADDING = 28
_LOGO_SIZE = 48
_LOGO_PATH = (
    Path(__file__).resolve().parents[2] / "resources" / "images" / "icon.png"
)
_NOTES_MAX_HEIGHT = 200
_NOTES_SCROLLBAR_ROOM = 10
_BYTES_PER_MB = 1024 * 1024
_DATE_LOCALES = {
    "tr": QLocale.Language.Turkish,
    "en": QLocale.Language.English,
}


class _State(Enum):
    AVAILABLE = "available"
    DOWNLOADING = "downloading"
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


def _button_row(*buttons: QPushButton) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(10)

    for button in buttons:
        row.addWidget(button, 1)

    return row


class UpdateDialog(CardDialog):
    """Sonraya bırakmak (Esc) hiçbir şey saklamaz; kurulum yalnızca
    `install_requested` ile, kullanıcının tıklamasıyla istenir."""

    install_requested = Signal(object)

    def __init__(
        self,
        parent: QWidget | None,
        result: UpdateResult,
        *,
        downloader: UpdateDownloader | None = None,
        current_version: str = APP_VERSION,
    ) -> None:
        super().__init__(parent, scaled_text(_DIALOG_WIDTH))

        self._result = result
        self._language = get_language_manager().current_language
        self._tr = get_language_manager().tr
        self._package_path: Path | None = None
        self._waiting_for_setup = False

        self._downloader = downloader or UpdateDownloader(self)
        self._downloader.progressed.connect(self._on_progress)
        self._downloader.succeeded.connect(self._on_downloaded)
        self._downloader.failed.connect(self.show_error)

        layout = QVBoxLayout(self._card)
        layout.setContentsMargins(
            _CARD_PADDING, _CARD_PADDING, _CARD_PADDING, 24
        )
        layout.setSpacing(0)
        layout.addLayout(self._build_header(current_version))

        # Her durumun düğmeleriyle ayrı paneli; yalnız biri görünür.
        self._primary: dict[_State, QPushButton] = {}
        self._panels = {
            _State.AVAILABLE: self._build_available(),
            _State.DOWNLOADING: self._build_downloading(),
            _State.ERROR: self._build_error(),
            _State.READY: self._build_ready(),
        }

        for panel in self._panels.values():
            layout.addWidget(panel)

        self._set_state(_State.AVAILABLE)
        self._cover_parent()

    # ------------------------------------------------------------------
    # Arayüz
    # ------------------------------------------------------------------

    def _build_header(self, current_version: str) -> QHBoxLayout:
        title = self._tr("update.title").format(version=self._result.version)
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
        parts = [
            self._tr("update.installed_version").format(
                version=current_version
            )
        ]

        if self._result.published is not None:
            day = self._result.published.astimezone().date()
            locale = QLocale(_DATE_LOCALES.get(self._language, "en"))
            parts.append(
                locale.toString(
                    QDate(day.year, day.month, day.day), "d MMMM yyyy"
                )
            )

        if self._result.package is not None:
            parts.append(format_file_size(self._result.package.size))

        return "  ·  ".join(parts)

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

        if self._result.package is None:
            primary = _primary_button(
                self._tr("settings.update_download"), self._open_and_close
            )
        else:
            primary = _primary_button(
                self._tr("update.download"), self._start_download
            )

        self._primary[_State.AVAILABLE] = primary
        later = _secondary_button(self._tr("update.later"), self.reject)
        layout.addLayout(_button_row(later, primary))
        layout.addSpacing(10)

        links = QHBoxLayout()
        links.addStretch(1)
        links.addWidget(
            _button("updateDialogLink", self._tr("update.skip"), self._skip)
        )
        links.addSpacing(12)
        links.addWidget(
            _button(
                "updateDialogLink",
                self._tr("update.all_changes"),
                self._open_release_page,
            )
        )
        links.addStretch(1)
        layout.addLayout(links)

        return panel

    def _build_downloading(self) -> QWidget:
        panel, layout = self._panel()

        self._progress = QProgressBar()
        self._progress.setObjectName("busyProgress")
        self._progress.setAccessibleName(self._tr("update.downloading"))
        self._progress.setTextVisible(False)

        self._amount = _label("appDialogBody")
        self._percent = _label("appDialogBody")
        self._percent.setAlignment(Qt.AlignmentFlag.AlignRight)

        figures = QHBoxLayout()
        figures.addWidget(self._amount, 1)
        figures.addWidget(self._percent, 1)

        self._cancel_button = _secondary_button(
            self._tr("update.cancel"), self._cancel_download
        )
        # Enter indirmeyi yanlışlıkla kesmesin.
        self._cancel_button.setAutoDefault(False)

        layout.addWidget(self._progress)
        layout.addSpacing(8)
        layout.addLayout(figures)
        layout.addSpacing(20)
        layout.addWidget(self._cancel_button)

        return panel

    def _build_error(self) -> QWidget:
        panel, layout = self._panel()

        self._error_label = _label("appDialogBody")
        retry = _primary_button(
            self._tr("update.retry"), self._start_download
        )
        self._primary[_State.ERROR] = retry

        layout.addWidget(self._error_label)
        layout.addSpacing(20)
        layout.addLayout(
            _button_row(
                _secondary_button(self._tr("update.close"), self.reject), retry
            )
        )

        return panel

    def _build_ready(self) -> QWidget:
        panel, layout = self._panel()
        package = self._result.package
        installs = package is not None and package.is_setup

        self._ready_text = self._tr(
            "update.ready_installed" if installs else "update.ready_portable"
        )
        self._ready_label = _label("appDialogBody", self._ready_text)
        self._launch_message = _label("updateDialogWarning")
        self._launch_message.setContentsMargins(0, 8, 0, 0)
        self._launch_message.hide()

        if installs:
            close_text = self._tr("update.later")
            primary = _primary_button(
                self._tr("update.start_setup"), self._request_install
            )
        else:
            close_text = self._tr("update.close")
            primary = _primary_button(
                self._tr("update.open_folder"), self._open_folder
            )

        self._primary[_State.READY] = primary
        self._ready_close_button = _secondary_button(close_text, self.reject)

        layout.addWidget(self._ready_label)
        layout.addWidget(self._launch_message)
        layout.addSpacing(20)
        layout.addLayout(_button_row(self._ready_close_button, primary))

        return panel

    def _set_state(self, state: _State) -> None:
        for key, panel in self._panels.items():
            panel.setVisible(key is state)

        primary = self._primary.get(state)

        if primary is None:
            self._cancel_button.setFocus()
            return

        primary.setDefault(True)
        primary.setFocus()

    # ------------------------------------------------------------------
    # Eylemler
    # ------------------------------------------------------------------

    def _open_release_page(self) -> None:
        QDesktopServices.openUrl(QUrl(self._result.url))

    def _open_and_close(self) -> None:
        self._open_release_page()
        self.accept()

    def _skip(self) -> None:
        app_settings.set_skipped_update_version(self._result.version)
        self.reject()

    def _start_download(self) -> None:
        package = self._result.package
        folder = updates_dir() if package.is_setup else downloads_dir()

        self._progress.setRange(0, package.size)
        self._on_progress(0)
        self._set_state(_State.DOWNLOADING)
        self._downloader.start(
            package, folder, keep_existing=not package.is_setup
        )

    def _cancel_download(self) -> None:
        self._downloader.cancel()
        self._set_state(_State.AVAILABLE)

    def _on_progress(self, received: int) -> None:
        total = self._result.package.size
        done = localize_number(f"{received / _BYTES_PER_MB:.1f}")

        self._progress.setValue(received)
        self._amount.setText(f"{done} / {format_file_size(total)}")
        self._percent.setText(
            self._tr("update.percent").format(percent=received * 100 // total)
        )

    def _on_downloaded(self, path: Path) -> None:
        self._package_path = path
        self._set_state(_State.READY)

    def show_error(self, error: DownloadError) -> None:
        self._error_label.setText(self._tr(f"update.error.{error.value}"))
        self._set_state(_State.ERROR)

    def show_launch_failed(self) -> None:
        self._show_launch_message("update.launch_failed")

    def show_setup_ended(self) -> None:
        """Kurulum, izin verilmediği ya da vazgeçildiği için başlamadı."""
        self.set_waiting_for_setup(False)
        self._show_launch_message("update.setup_ended")

    def set_waiting_for_setup(self, waiting: bool) -> None:
        self._waiting_for_setup = waiting
        self._ready_label.setText(
            self._tr("update.waiting_for_setup")
            if waiting
            else self._ready_text
        )
        self._ready_close_button.setVisible(not waiting)
        self._primary[_State.READY].setVisible(not waiting)

        if not waiting:
            self._primary[_State.READY].setFocus()

    def _show_launch_message(self, key: str) -> None:
        self._launch_message.setText(self._tr(key))
        self._launch_message.show()

    def _request_install(self) -> None:
        self._launch_message.hide()
        self.install_requested.emit(self._package_path)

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
        # Kurulum başlayana ya da kapanana kadar pencere bekler.
        if self._waiting_for_setup:
            return

        # İndirme sürerken Esc önce yalnız indirmeyi iptal eder.
        if self._downloader.is_running:
            self._cancel_download()
            return

        super().reject()

    def done(self, result: int) -> None:
        self._downloader.cancel()
        super().done(result)

    def mousePressEvent(self, event) -> None:
        # Kartın dışına yanlışlıkla tıklamak süren indirmeyi kesmesin.
        if not self._downloader.is_running:
            super().mousePressEvent(event)
