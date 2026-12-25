"""Canlı önizlemeli araç sayfalarının ortak iskeleti: önizleme oturumunun
yaşam döngüsü, sayfa gezinme, hata metinleri ve işlem sırası."""

import qtawesome as qta
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QPushButton

from pdf_reme.presentation.components.preview_panel import PreviewPanel
from pdf_reme.presentation.components.preview_session import PreviewSession
from pdf_reme.presentation.components.preview_split import PreviewSplit
from pdf_reme.presentation.pages.pdf_tool_page import PdfToolPage
from pdf_reme.presentation.widgets.app_dialog import AppDialog

_SHUTDOWN_WAIT_MS = 5_000
# Önizlemesi bu nedenlerle açılamayan dosya işlenemez.
_BLOCKING_REASONS = (
    "encrypted",
    "signed",
    "corrupt_pdf",
    "source_too_large",
)
# Ortak hata metni sıkıştırmadan söz eden nedenler.
_OWN_ERROR_REASONS = ("signed", "source_too_large")


class PreviewToolPage(PdfToolPage):
    """Alt sınıf `_build_content` içinde `_preview` ve `_split` alanlarını
    kurar. Ek çeviri anahtarları: `{KEY}.title`, `{KEY}.reset`,
    `{KEY}.action`, `{KEY}.busy`, `{KEY}.error.*`."""

    _preview: PreviewPanel
    _split: PreviewSplit

    def _init_state(self) -> None:
        self.setObjectName(f"{self.KEY}Page")

        self._session = self._create_session()
        self._page = 1
        self._page_count = 0
        self._shown_page = 0
        self._preview_error: str | None = None
        self._blocked = False
        self._closing = False
        # Ekran gizliyken önizleme dosyayı açık tutmaz.
        self._is_suspended = False

    # ------------------------------------------------------------------
    # Alt sınıf kancaları
    # ------------------------------------------------------------------

    def _create_session(self) -> PreviewSession:
        raise NotImplementedError

    def _preview_path(self) -> str | None:
        """Önizlenen belge."""
        raise NotImplementedError

    def _preview_options(self) -> object | None:
        """Oturuma iletilen seçenekler; None ise istek gönderilmez."""
        raise NotImplementedError

    def _status_text(self) -> str:
        raise NotImplementedError

    def _on_preview_shown(self, preview: object) -> None:
        """Yeni çizim ekrana geldi."""

    def _update_view(self) -> None:
        raise NotImplementedError

    def _on_reset(self) -> None:
        raise NotImplementedError

    def _on_run(self) -> None:
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Yerleşim
    # ------------------------------------------------------------------

    def _build_action_row(self) -> QHBoxLayout:
        row = QHBoxLayout()

        self._reset_button = QPushButton()
        self._reset_button.setObjectName("opSecondaryButton")
        self._reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reset_button.clicked.connect(self._on_reset)

        self._run_button = QPushButton()
        self._run_button.setObjectName("opPrimaryButton")
        self._run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._run_button.clicked.connect(self._on_run)

        row.addWidget(self._reset_button)
        row.addStretch(1)
        row.addWidget(self._run_button)

        return row

    def _connect_preview(self) -> None:
        self._preview.page_selected.connect(self._show_page)
        self._session.opened.connect(self._on_opened)
        self._session.rendered.connect(self._on_rendered)
        self._session.failed.connect(self._on_preview_failed)
        self._session.busy_changed.connect(self._preview.set_updating)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)

        margins = self.layout().contentsMargins()
        self._split.fit_to(self.width() - margins.left() - margins.right())

    def hideEvent(self, event) -> None:
        super().hideEvent(event)

        # `spontaneous`: pencere simge durumuna küçültüldü.
        if (
            self._paths
            and not event.spontaneous()
            and not self._closing
            and not self._runner.is_running
        ):
            self._is_suspended = True
            self._session.open(None)

    def showEvent(self, event) -> None:
        super().showEvent(event)

        if self._is_suspended and not self._closing:
            self._is_suspended = False
            self._session.open(self._preview_path())
            self._request_preview(immediate=True)

    def _retranslate_content(self) -> None:
        tr = self._language_manager.tr

        self._title_label.setText(tr(f"{self.KEY}.title"))
        self._preview.retranslate_ui()
        self._reset_button.setText(tr(f"{self.KEY}.reset"))
        self._run_button.setText(tr(f"{self.KEY}.action"))

        if self._paths:
            self._refresh_preview_texts()

    def _apply_content_theme(self) -> None:
        self._run_button.setIcon(
            qta.icon(self.ICON, color="#FFFFFF", color_disabled="#FFFFFF")
        )
        self._reset_button.setIcon(
            qta.icon("fa5s.undo", color=self._theme_manager.icon_color())
        )
        self._preview.apply_theme()

    # ------------------------------------------------------------------
    # Önizleme
    # ------------------------------------------------------------------

    def _open_preview(self, path: str | None) -> None:
        """Belgeyi ilk sayfasından önizler; None önizlemeyi kapatır."""
        self._closing = False
        self._is_suspended = False
        self._page = 1
        self._shown_page = 0
        self._preview_error = None
        self._blocked = False
        self._preview.view.clear()
        self._preview.set_outside_selection(False)

        info = self._infos.get(path)
        self._set_page_count(info.page_count if info else 0)
        self._session.open(path)

        if path:
            self._refresh_preview_texts()
            self._request_preview(immediate=True)

    def clear_files(self) -> None:
        # Açık oturum, şifresi çözülmüş kopyanın silinmesini engellemesin.
        self._session.release()
        super().clear_files()

    def _set_page_count(self, page_count: int) -> None:
        self._page_count = page_count
        self._preview.set_page(self._page, page_count)

    def _request_preview(self, *, immediate: bool = False) -> None:
        if not self._paths or not self._page_count:
            return

        options = self._preview_options()

        if options is not None:
            self._session.request(self._page, options, immediate=immediate)

    def _show_page(self, page: int) -> None:
        self._page = page
        self._preview_error = None
        self._set_page_count(self._page_count)
        self._refresh_preview_texts()
        self._update_view()
        self._request_preview(immediate=True)

    def _on_opened(self, page_count: int) -> None:
        if page_count != self._page_count:
            self._page = max(1, min(self._page, page_count))
            self._set_page_count(page_count)
            self._request_preview(immediate=True)

    def _on_rendered(
        self,
        page: int,
        preview: object,
        before: tuple,
        after: tuple,
    ) -> None:
        view = self._preview.view

        # Yeni sayfa sığdırılır; aynı sayfada yakınlaştırma korunur.
        if page != self._shown_page:
            view.clear()

        view.set_images(before, after)
        self._shown_page = page
        self._preview_error = None
        self._on_preview_shown(preview)
        self._refresh_preview_texts()

    def _on_preview_failed(self, reason: str, page: int) -> None:
        self._preview_error = reason
        self._blocked = page == 0 and reason in _BLOCKING_REASONS

        if page != self._shown_page:
            self._preview.view.clear()
            self._shown_page = 0

        self._refresh_preview_texts()
        self._update_view()

    def _refresh_preview_texts(self) -> None:
        """Tuval iletisi ve durum satırı."""
        view = self._preview.view
        error = self._preview_error

        if not view.has_images:
            view.set_message(
                self._error_text(error)
                if error
                else self._language_manager.tr("preview.loading")
            )

        if error:
            status = self._error_text(error) if view.has_images else ""
        else:
            status = self._status_text()

        self._preview.set_status(status)

    def _error_text(self, reason: str) -> str:
        prefix = self.KEY if reason in _OWN_ERROR_REASONS else "op"

        return self._language_manager.tr(f"{prefix}.error.{reason}")

    # ------------------------------------------------------------------
    # İşlem
    # ------------------------------------------------------------------

    def _start_task(self, task) -> None:
        """`task(report, cancellation)`; süren önizlemeyle çakışmaz."""
        self._session.pause()

        if not self._run_task(
            self._session.exclusive(task),
            self._language_manager.tr(f"{self.KEY}.busy"),
            with_progress=True,
            cancellable=True,
        ):
            self._session.resume()

    def _on_cancelled(self) -> None:
        super()._on_cancelled()

        self._run_button.setFocus()
        self._session.resume()

    def _on_errored(self, error) -> None:
        if self._closing:
            return

        super()._on_errored(error)

        self._session.resume()

    def _handle_error_reason(self, reason: str) -> bool:
        if reason not in _OWN_ERROR_REASONS:
            return False

        AppDialog.inform(
            self,
            title=self._language_manager.tr(f"{self.KEY}.error_title"),
            body=self._error_text(reason),
            variant="danger",
            icon_name="fa5s.exclamation",
        )

        return True

    def _localize(self, number: str) -> str:
        if self._language_manager.current_language == "tr":
            return number.replace(".", ",")

        return number

    def _format_size(self, size_bytes: int) -> str:
        return self._localize(super()._format_size(size_bytes))

    def shutdown(self) -> None:
        self._closing = True
        self._session.pause()
        self._runner.stop(_SHUTDOWN_WAIT_MS)
        self._session.shutdown()
        self._resolver.clear()
