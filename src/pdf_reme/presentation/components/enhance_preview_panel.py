"""Önizleme kartı: karşılaştırma tuvali, görünüm, sayfa ve yakınlaştırma
denetimleri, durum satırı."""

from collections.abc import Callable

import qtawesome as qta
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIntValidator
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.presentation.components.before_after_view import (
    MAX_ZOOM,
    MIN_ZOOM,
    ZOOM_STEP,
    BeforeAfterView,
    ViewMode,
)
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.theme import get_theme_manager

_PAGE_INPUT_WIDTH = 56
_PAGE_INPUT_MAX = 999_999
# Boş durum satırı da yer tutar; önizleme zıplamaz.
_STATUS_MIN_HEIGHT = 18
_DISABLED_ICON_OPACITY = 0.35


def _overlay_label(object_name: str) -> QLabel:
    label = QLabel()
    label.setObjectName(object_name)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    label.hide()

    return label


class EnhancePreviewPanel(QFrame):
    page_selected = Signal(int)

    def __init__(
        self,
        make_segment: Callable,
        icon_button: Callable,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)

        self.setObjectName("opCard")

        self._language_manager = get_language_manager()
        self._theme_manager = get_theme_manager()
        self._page = 1
        self._page_count = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(10)

        mode_field, mode_caption, self.mode_buttons = make_segment(
            tuple(mode.value for mode in ViewMode)
        )
        mode_caption.hide()

        for button in self.mode_buttons.values():
            button.clicked.connect(self._on_mode_changed)

        self.view = BeforeAfterView()
        self.view.zoom_changed.connect(self._update_zoom)

        self.badge = _overlay_label("enhanceBadge")
        self.chip = _overlay_label("enhanceChip")

        overlay = QGridLayout(self.view)
        overlay.setContentsMargins(10, 10, 10, 10)
        overlay.setRowStretch(0, 1)
        overlay.setColumnStretch(1, 1)
        overlay.addWidget(self.badge, 1, 0)
        overlay.addWidget(self.chip, 1, 2)

        layout.addWidget(mode_field)
        layout.addWidget(self.view, 1)
        layout.addLayout(self._build_controls(icon_button))

        self.status_label = QLabel()
        self.status_label.setObjectName("opHint")
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumHeight(_STATUS_MIN_HEIGHT)
        layout.addWidget(self.status_label)

        self.set_page(1, 0)
        self._update_zoom(self.view.zoom)

    def _build_controls(self, icon_button: Callable) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(4)

        self.previous_button = icon_button(
            "fa5s.chevron-left", lambda: self._go_to(self._page - 1)
        )
        self.next_button = icon_button(
            "fa5s.chevron-right", lambda: self._go_to(self._page + 1)
        )

        self.page_input = QLineEdit()
        self.page_input.setObjectName("opInput")
        self.page_input.setFixedSize(_PAGE_INPUT_WIDTH, 30)
        self.page_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_input.setValidator(
            QIntValidator(1, _PAGE_INPUT_MAX, self.page_input)
        )
        self.page_input.editingFinished.connect(self._on_page_entered)

        self.page_total_label = QLabel()
        self.page_total_label.setObjectName("opFieldLabel")

        self.zoom_out_button = icon_button(
            "fa5s.search-minus", lambda: self.view.zoom_by(1 / ZOOM_STEP)
        )
        self.zoom_in_button = icon_button(
            "fa5s.search-plus", lambda: self.view.zoom_by(ZOOM_STEP)
        )
        self.fit_button = icon_button("fa5s.expand", self.view.fit)

        self.zoom_label = QLabel()
        self.zoom_label.setObjectName("opFieldLabel")
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_label.setMinimumWidth(42)

        for widget in (
            self.previous_button,
            self.page_input,
            self.page_total_label,
            self.next_button,
        ):
            row.addWidget(widget)

        row.addStretch(1)

        for widget in (
            self.zoom_out_button,
            self.zoom_label,
            self.zoom_in_button,
            self.fit_button,
        ):
            row.addWidget(widget)

        return row

    # ------------------------------------------------------------------
    # Durum
    # ------------------------------------------------------------------

    def set_page(self, page: int, page_count: int) -> None:
        self._page = page
        self._page_count = page_count
        self.page_input.setText(str(page) if page_count else "")
        self.page_input.setEnabled(page_count > 1)
        self.page_total_label.setText(f"/ {page_count}" if page_count else "")
        self.previous_button.setEnabled(page > 1)
        self.next_button.setEnabled(page < page_count)

    def set_updating(self, updating: bool) -> None:
        self.chip.setVisible(updating)

    def set_outside_selection(self, outside: bool) -> None:
        self.badge.setVisible(outside)

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _go_to(self, page: int) -> None:
        page = max(1, min(self._page_count, page))

        if self._page_count and page != self._page:
            self.page_selected.emit(page)

    def _on_page_entered(self) -> None:
        text = self.page_input.text()

        if text.isdecimal():
            self._go_to(int(text))

        # Aralık dışı veya boş giriş geçerli sayfaya döner.
        self.set_page(self._page, self._page_count)

    def _on_mode_changed(self) -> None:
        mode = next(
            key
            for key, button in self.mode_buttons.items()
            if button.isChecked()
        )
        self.view.set_mode(ViewMode(mode))

    def _update_zoom(self, zoom: float) -> None:
        value = self._language_manager.tr("common.percent")
        self.zoom_label.setText(value.format(value=round(zoom * 100)))
        self.zoom_out_button.setEnabled(zoom > MIN_ZOOM)
        self.zoom_in_button.setEnabled(zoom < MAX_ZOOM)

    # ------------------------------------------------------------------
    # i18n / tema
    # ------------------------------------------------------------------

    def retranslate_ui(self) -> None:
        tr = self._language_manager.tr

        for key, button in self.mode_buttons.items():
            button.setText(tr(f"enhance.view.{key}"))

        self.view.set_labels(
            tr("enhance.view.before_label"), tr("enhance.view.after_label")
        )
        self.view.setAccessibleName(tr("enhance.view.accessible"))
        self.view.setAccessibleDescription(tr("enhance.view.keys"))
        self.badge.setText(tr("enhance.preview.outside_selection"))
        self.chip.setText(tr("enhance.preview.updating"))

        for widget, key in (
            (self.previous_button, "enhance.preview.previous"),
            (self.next_button, "enhance.preview.next"),
            (self.page_input, "enhance.preview.page_number"),
            (self.zoom_out_button, "enhance.preview.zoom_out"),
            (self.zoom_in_button, "enhance.preview.zoom_in"),
            (self.fit_button, "enhance.preview.fit"),
        ):
            widget.setToolTip(tr(key))
            widget.setAccessibleName(tr(key))

        self._update_zoom(self.view.zoom)

    def apply_theme(self) -> None:
        color = QColor(self._theme_manager.icon_color())
        disabled = QColor(color)
        disabled.setAlphaF(_DISABLED_ICON_OPACITY)

        for button, icon_name in (
            (self.previous_button, "fa5s.chevron-left"),
            (self.next_button, "fa5s.chevron-right"),
            (self.zoom_out_button, "fa5s.search-minus"),
            (self.zoom_in_button, "fa5s.search-plus"),
            (self.fit_button, "fa5s.expand"),
        ):
            button.setIcon(
                qta.icon(icon_name, color=color, color_disabled=disabled)
            )

        self.view.update()
