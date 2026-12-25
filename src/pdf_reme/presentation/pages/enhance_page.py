"""Tarama ve Görüntü İyileştirme: canlı önizlemeli iyileştirme aracı."""

from dataclasses import replace
from pathlib import Path

from PySide6.QtWidgets import (
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.application.enhancement.options import (
    ScanEnhancementOptions,
)
from pdf_reme.application.enhancement.result import (
    EnhancementOutcome,
    PagePreview,
    PageResult,
    PageTreatment,
)
from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.components.before_after_view import build_pyramid
from pdf_reme.presentation.components.enhance_preview_panel import (
    EnhancePreviewPanel,
)
from pdf_reme.presentation.components.enhance_settings_panel import (
    EnhanceSettingsPanel,
)
from pdf_reme.presentation.components.preview_session import PreviewSession
from pdf_reme.presentation.components.preview_split import PreviewSplit
from pdf_reme.presentation.pages.preview_tool_page import PreviewToolPage
from pdf_reme.presentation.pages.split_page import _format_page_ranges

_ROW_GAP = 12
# Çıktı kaynağın bu katını aşınca sıkıştırma önerilir.
_NOTABLE_GROWTH = 1.2


def _comparison_layers(preview: PagePreview) -> tuple[tuple, tuple]:
    return build_pyramid(preview.before), build_pyramid(preview.after)


class EnhancePage(PreviewToolPage):
    KEY = "enhance"
    MULTIPLE = False
    ICON = "fa5s.magic"
    ACCENT = "sky"
    REJECTS_SIGNED = True

    def _init_state(self) -> None:
        super()._init_state()

        self._result: PageResult | None = None
        self._auto_name = ""

    def _create_session(self) -> PreviewSession:
        # Önizleme sınıfı çağrıda aranır; testler yerine sahtesini koyar.
        return PreviewSession(
            lambda path: backend_gateway.EnhancementPreview(path),
            _comparison_layers,
            self,
        )

    # ------------------------------------------------------------------
    # Yerleşim
    # ------------------------------------------------------------------

    def _build_content(self) -> QWidget:
        page = QWidget()

        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(_ROW_GAP)

        self._file_holder = QVBoxLayout()
        self._file_holder.setContentsMargins(0, 0, 0, 0)
        self._file_row: QWidget | None = None

        self._preview = EnhancePreviewPanel(
            self._make_segment, self._icon_button
        )
        self._settings = EnhanceSettingsPanel(
            self._make_segment, self._make_field, self._make_line_edit
        )
        self._split = PreviewSplit(self._preview, self._settings)

        layout.addLayout(self._file_holder)
        layout.addWidget(self._split, 1)
        layout.addLayout(self._build_action_row())

        self._settings.changed.connect(self._request_preview)
        self._settings.selection_changed.connect(self._update_view)
        self._settings.page_toggle_requested.connect(
            self._settings.toggle_current_page
        )
        self._connect_preview()

        return page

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
            self._label_remove_button()
            self._apply_tab_order()

        self._update_view()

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
        self._settings.retranslate_ui()

        if self._paths and (
            self._settings.name_input.text() == self._auto_name
        ):
            self._set_default_name()

        super()._retranslate_content()

    def _apply_content_theme(self) -> None:
        super()._apply_content_theme()
        self._settings.apply_theme()

    def _on_files_changed(self) -> None:
        self._result = None
        self._settings.reset()

        if self._paths:
            self._set_default_name()
        else:
            self._settings.name_input.clear()

        self._open_preview(self._preview_path())

    def _set_default_name(self) -> None:
        suffix = self._language_manager.tr("enhance.name_suffix")
        self._auto_name = f"{Path(self._paths[0]).stem}{suffix}"
        self._settings.name_input.setText(self._auto_name)

    # ------------------------------------------------------------------
    # Önizleme
    # ------------------------------------------------------------------

    def _preview_path(self) -> str | None:
        return self._paths[0] if self._paths else None

    def _preview_options(self) -> ScanEnhancementOptions:
        return self._settings.options()

    def _set_page_count(self, page_count: int) -> None:
        super()._set_page_count(page_count)
        self._settings.set_pages(page_count, self._page)

    def _show_page(self, page: int) -> None:
        self._result = None
        super()._show_page(page)

    def _on_preview_shown(self, preview: PagePreview) -> None:
        self._result = preview.result
        self._settings.show_auto_values(preview.result.adjustments)

    def _status_text(self) -> str:
        tr = self._language_manager.tr
        result = self._result

        if result is None:
            return ""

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

        if result.has_upright_items:
            parts.append(tr("enhance.status.upright_items"))

        return "  •  ".join(parts) or tr("enhance.status.done")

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

        self._start_task(
            lambda report, cancellation: backend_gateway.enhance_pdf(
                path, name, options, report, cancellation
            )
        )

    def _handle_result(self, result) -> None:
        if self._closing:
            return

        # Sonuç penceresinin arkasındaki alanlar kilitli kalmasın.
        self._update_view()

        tr = self._language_manager.tr
        body = tr("enhance.success_body")

        if result.outcome.size_ratio > _NOTABLE_GROWTH:
            body = f"{body}\n\n{tr('enhance.success_larger')}"

        upright = {
            page.page_number
            for page in result.outcome.pages
            if page.has_upright_items
        }

        if upright:
            notice = tr("enhance.success_upright_items").format(
                pages=_format_page_ranges(upright)
            )
            body = f"{body}\n\n{notice}"

        self._show_result(
            title=tr("enhance.success_title"),
            body=body,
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
