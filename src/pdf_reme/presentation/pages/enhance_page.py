"""Tarama ve Görüntü İyileştirme: canlı önizlemeli iyileştirme aracı."""

from dataclasses import replace
from pathlib import Path

import qtawesome as qta
from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import (
    QBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.application.enhancement.result import (
    EnhancementOutcome,
    PagePreview,
    PageResult,
    PageTreatment,
)
from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.components.enhance_preview_panel import (
    EnhancePreviewPanel,
)
from pdf_reme.presentation.components.enhance_preview_session import (
    EnhancePreviewSession,
)
from pdf_reme.presentation.components.enhance_settings_panel import (
    EnhanceSettingsPanel,
)
from pdf_reme.presentation.pages.pdf_tool_page import PdfToolPage
from pdf_reme.presentation.pages.split_page import _format_page_ranges
from pdf_reme.presentation.widgets.app_dialog import AppDialog

_SETTINGS_WIDTH = 340
_PREVIEW_MIN_WIDTH = 400
_COLUMN_GAP = 12
# Bundan dar sayfada ayarlar önizlemenin altına iner.
_STACK_BELOW_WIDTH = _PREVIEW_MIN_WIDTH + _COLUMN_GAP + _SETTINGS_WIDTH
_VIEW_MIN_HEIGHT = 200
_STACKED_VIEW_MIN_HEIGHT = 360
# En küçük pencerede dosya satırına sığan ad genişliği.
_FILE_NAME_WIDTH = 600
# Qt'nin QWIDGETSIZE_MAX değeri: sabit genişliği geri alır.
_UNBOUNDED_WIDTH = 16_777_215
_SHUTDOWN_WAIT_MS = 5_000
# Önizlemesi bu nedenlerle açılamayan dosya iyileştirilemez.
_BLOCKING_REASONS = (
    "encrypted",
    "signed",
    "corrupt_pdf",
    "source_too_large",
)
# Ortak hata metni sıkıştırmadan söz eden nedenler.
_OWN_ERROR_REASONS = ("signed", "source_too_large")


class _SettingsScroll(QScrollArea):
    """Yan sütunda kendi içinde kayar; alta inince içeriği kadar yer ister."""

    def __init__(self, content: QWidget) -> None:
        super().__init__()

        # setWidget olay süzgecini hemen çağırır.
        self._stacked = False
        self.setObjectName("dashboardScrollArea")
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.setWidget(content)

    def set_stacked(self, stacked: bool) -> None:
        self._stacked = stacked

        if stacked:
            self.setMinimumWidth(0)
            self.setMaximumWidth(_UNBOUNDED_WIDTH)
        else:
            self.setFixedWidth(_SETTINGS_WIDTH)

        self.updateGeometry()

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()

        if self._stacked:
            hint.setHeight(
                self.widget().layout().totalHeightForWidth(self.width())
            )

        return hint

    def eventFilter(self, watched, event) -> bool:
        if (
            self._stacked
            and watched is self.widget()
            and event.type() == QEvent.Type.LayoutRequest
        ):
            self.updateGeometry()

        return super().eventFilter(watched, event)


class EnhancePage(PdfToolPage):
    KEY = "enhance"
    MULTIPLE = False
    ICON = "fa5s.magic"
    ACCENT = "sky"

    def _init_state(self) -> None:
        self.setObjectName("enhancePage")

        self._session = EnhancePreviewSession(self)
        self._page = 1
        self._page_count = 0
        self._shown_page = 0
        self._result: PageResult | None = None
        self._preview_error: str | None = None
        self._blocked = False
        self._auto_name = ""
        self._closing = False
        # Ekran gizliyken önizleme dosyayı açık tutmaz.
        self._is_suspended = False

    # ------------------------------------------------------------------
    # Yerleşim
    # ------------------------------------------------------------------

    def _build_content(self) -> QWidget:
        page = QWidget()

        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(_COLUMN_GAP)

        self._file_holder = QVBoxLayout()
        self._file_holder.setContentsMargins(0, 0, 0, 0)
        self._file_row: QWidget | None = None

        self._preview = EnhancePreviewPanel(
            self._make_segment, self._icon_button
        )
        self._settings = EnhanceSettingsPanel(
            self._make_segment, self._make_field, self._make_line_edit
        )
        self._settings_scroll = _SettingsScroll(self._settings)

        body = QWidget()
        body.setObjectName("dashboardContent")

        self._body_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(_COLUMN_GAP)
        self._body_layout.addWidget(self._preview, 1)
        self._body_layout.addWidget(self._settings_scroll)

        scroll = QScrollArea()
        scroll.setObjectName("dashboardScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(body)

        layout.addLayout(self._file_holder)
        layout.addWidget(scroll, 1)
        layout.addLayout(self._build_action_row())

        self._set_stacked(False)
        self._connect_signals()

        return page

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

    def _connect_signals(self) -> None:
        self._settings.changed.connect(self._request_preview)
        self._settings.selection_changed.connect(self._update_view)
        self._settings.page_toggle_requested.connect(
            self._settings.toggle_current_page
        )
        self._preview.page_selected.connect(self._show_page)
        self._session.opened.connect(self._on_opened)
        self._session.rendered.connect(self._on_rendered)
        self._session.failed.connect(self._on_preview_failed)
        self._session.busy_changed.connect(self._preview.set_updating)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)

        margins = self.layout().contentsMargins()
        width = self.width() - margins.left() - margins.right()
        self._set_stacked(width < _STACK_BELOW_WIDTH)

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
            self._session.open(self._paths[0])
            self._request_preview(immediate=True)

    def _set_stacked(self, stacked: bool) -> None:
        self._body_layout.setDirection(
            QBoxLayout.Direction.TopToBottom
            if stacked
            else QBoxLayout.Direction.LeftToRight
        )
        self._settings_scroll.set_stacked(stacked)
        self._preview.view.setMinimumHeight(
            _STACKED_VIEW_MIN_HEIGHT if stacked else _VIEW_MIN_HEIGHT
        )

    # ------------------------------------------------------------------
    # Kabuk kancaları
    # ------------------------------------------------------------------

    def _refresh_content(self) -> None:
        if self._file_row is not None:
            self._file_holder.removeWidget(self._file_row)
            self._file_row.deleteLater()
            self._file_row = None

        if self._paths:
            self._file_row = self._build_file_row(self._paths[0])
            self._file_holder.addWidget(self._file_row)
            self._elide_file_name()
            self._label_remove_button()
            self._apply_tab_order()

        self._update_view()

    def _elide_file_name(self) -> None:
        """Uzun ad sayfayı yatayda taşırmasın; tamamı ipucunda."""
        label = self._file_row.findChild(QLabel, "opFileName")
        name = label.text()

        label.ensurePolished()
        label.setText(
            label.fontMetrics().elidedText(
                name, Qt.TextElideMode.ElideMiddle, _FILE_NAME_WIDTH
            )
        )
        label.setToolTip(name)

    def _label_remove_button(self) -> None:
        label = self._language_manager.tr("enhance.remove_file")

        for button in self._file_row.findChildren(QPushButton):
            button.setAccessibleName(label)
            button.setToolTip(label)

    def _apply_tab_order(self) -> None:
        """Sonradan kurulan dosya satırı odak sırasında başa gelir."""
        first = next(iter(self._preview.mode_buttons.values()))

        for button in self._file_row.findChildren(QPushButton):
            QWidget.setTabOrder(first.previousInFocusChain(), button)
            QWidget.setTabOrder(button, first)

    def _retranslate_content(self) -> None:
        tr = self._language_manager.tr

        self._title_label.setText(tr("enhance.title"))
        self._preview.retranslate_ui()
        self._settings.retranslate_ui()
        self._reset_button.setText(tr("enhance.reset"))
        self._run_button.setText(tr("enhance.action"))

        if self._paths:
            if self._settings.name_input.text() == self._auto_name:
                self._set_default_name()

            self._refresh_preview_texts()

    def _apply_content_theme(self) -> None:
        self._run_button.setIcon(
            qta.icon(self.ICON, color="#FFFFFF", color_disabled="#FFFFFF")
        )
        self._reset_button.setIcon(
            qta.icon("fa5s.undo", color=self._theme_manager.icon_color())
        )
        self._preview.apply_theme()
        self._settings.apply_theme()

    def _on_files_changed(self) -> None:
        self._closing = False
        self._is_suspended = False
        self._page = 1
        self._shown_page = 0
        self._result = None
        self._preview_error = None
        self._blocked = False
        self._settings.reset()
        self._preview.view.clear()
        self._preview.set_outside_selection(False)

        path = self._paths[0] if self._paths else None
        info = self._infos.get(path)
        self._set_page_count(info.page_count if info else 0)

        if path:
            self._set_default_name()
            self._refresh_preview_texts()
        else:
            self._settings.name_input.clear()

        self._session.open(path)

        if path:
            self._request_preview(immediate=True)

    def clear_files(self) -> None:
        # Açık oturum, şifresi çözülmüş kopyanın silinmesini engellemesin.
        self._session.release()
        super().clear_files()

    def _set_default_name(self) -> None:
        suffix = self._language_manager.tr("enhance.name_suffix")
        self._auto_name = f"{Path(self._paths[0]).stem}{suffix}"
        self._settings.name_input.setText(self._auto_name)

    # ------------------------------------------------------------------
    # Önizleme
    # ------------------------------------------------------------------

    def _set_page_count(self, page_count: int) -> None:
        self._page_count = page_count
        self._preview.set_page(self._page, page_count)
        self._settings.set_pages(page_count, self._page)

    def _request_preview(self, *, immediate: bool = False) -> None:
        if self._paths and self._page_count:
            self._session.request(
                self._page, self._settings.options(), immediate=immediate
            )

    def _show_page(self, page: int) -> None:
        self._page = page
        self._result = None
        self._preview_error = None
        self._set_page_count(self._page_count)
        self._refresh_preview_texts()
        self._update_view()
        self._request_preview(immediate=True)

    def _on_opened(self, page_count: int) -> None:
        if page_count != self._page_count:
            self._set_page_count(page_count)
            self._request_preview(immediate=True)

    def _on_rendered(
        self,
        page: int,
        preview: PagePreview,
        before: tuple,
        after: tuple,
    ) -> None:
        view = self._preview.view

        # Yeni sayfa sığdırılır; aynı sayfada yakınlaştırma korunur.
        if page != self._shown_page:
            view.clear()

        view.set_images(before, after)
        self._shown_page = page
        self._result = preview.result
        self._preview_error = None
        self._settings.show_auto_values(preview.result.adjustments)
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
                else self._language_manager.tr("enhance.preview.loading")
            )

        if error:
            status = self._error_text(error) if view.has_images else ""
        elif self._result is not None:
            status = self._status_text(self._result)
        else:
            status = ""

        self._preview.set_status(status)

    def _status_text(self, result: PageResult) -> str:
        tr = self._language_manager.tr

        if result.skip_reason is not None:
            return tr(f"enhance.status.skipped.{result.skip_reason.value}")

        parts = []

        if round(result.angle, 1):
            direction = "counter" if result.angle > 0 else "clockwise"
            parts.append(
                tr("enhance.status.deskewed").format(
                    angle=self._localize(f"{abs(result.angle):.1f}"),
                    direction=tr(f"enhance.angle.{direction}"),
                )
            )

        if result.cropped:
            parts.append(tr("enhance.status.cropped"))

        if result.treatment is PageTreatment.RASTER:
            parts.append(tr("enhance.status.raster"))

        if result.is_coarse:
            parts.append(tr("enhance.status.coarse"))

        return "  •  ".join(parts) or tr("enhance.status.done")

    def _error_text(self, reason: str) -> str:
        prefix = "enhance" if reason in _OWN_ERROR_REASONS else "op"

        return self._language_manager.tr(f"{prefix}.error.{reason}")

    # ------------------------------------------------------------------
    # Durum
    # ------------------------------------------------------------------

    def _update_view(self) -> None:
        # Alanlar kurulurken gelen sinyaller yok sayılır.
        if not hasattr(self, "_run_button"):
            return

        valid, pages = self._settings.selected_pages()
        idle = bool(self._paths) and not self._runner.is_running

        self._run_button.setEnabled(
            idle
            and valid
            and not self._blocked
            and bool(self._settings.name_input.text().strip())
        )
        self._reset_button.setEnabled(idle)
        self._preview.set_outside_selection(
            pages is not None and self._page not in pages
        )

    def _on_reset(self) -> None:
        self._settings.reset()
        self._update_view()
        self._request_preview()

    # ------------------------------------------------------------------
    # İyileştirme ve sonuç
    # ------------------------------------------------------------------

    def _on_run(self) -> None:
        if not self._run_button.isEnabled():
            return

        path = self._paths[0]
        name = self._settings.name_input.text().strip()
        _, pages = self._settings.selected_pages()
        options = replace(self._settings.options(), pages=pages)

        def task(report, cancellation):
            return backend_gateway.enhance_pdf(
                path, name, options, report, cancellation
            )

        self._session.pause()

        if not self._run_task(
            self._session.exclusive(task),
            self._language_manager.tr("enhance.busy"),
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
            title=self._language_manager.tr("enhance.error_title"),
            body=self._error_text(reason),
            variant="danger",
            icon_name="fa5s.exclamation",
        )

        return True

    def _handle_result(self, result) -> None:
        if self._closing:
            return

        # Sonuç penceresinin arkasındaki alanlar kilitli kalmasın.
        self._update_view()

        tr = self._language_manager.tr

        self._show_result(
            title=tr("enhance.success_title"),
            body=tr("enhance.success_body"),
            documents=[result.document],
            view_on_confirm=True,
            details=self._result_details(result.outcome),
        )

        self.clear_files()
        self._session.resume()

    def _result_details(
        self,
        outcome: EnhancementOutcome,
    ) -> list[tuple[str, str]]:
        tr = self._language_manager.tr

        rows = [
            ("processed", f"{outcome.enhanced_count} / {len(outcome.pages)}"),
            ("deskewed", str(outcome.deskewed_count)),
        ]

        if outcome.skipped_pages:
            rows.append(("skipped", self._skipped_text(outcome)))

        if outcome.rasterized_count:
            rows.append(("rasterized", str(outcome.rasterized_count)))

        seconds = self._localize(f"{outcome.elapsed_seconds:.1f}")
        rows += [
            ("before", self._format_size(outcome.original_size_bytes)),
            ("after", self._format_size(outcome.output_size_bytes)),
            ("duration", tr("enhance.result.seconds").format(value=seconds)),
        ]

        return [(tr(f"enhance.result.{key}"), value) for key, value in rows]

    def _skipped_text(self, outcome: EnhancementOutcome) -> str:
        """Atlanan sayfalar, nedenine göre birer satır."""
        groups: dict[str, set[int]] = {}

        for page in outcome.skipped_pages:
            groups.setdefault(page.skip_reason.value, set()).add(
                page.page_number
            )

        return "\n".join(
            f"{self._language_manager.tr(f'enhance.skip.{reason}')}: "
            f"{_format_page_ranges(numbers)}"
            for reason, numbers in groups.items()
        )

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
