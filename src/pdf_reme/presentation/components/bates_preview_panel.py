"""Numaralandırma önizlemesi: belgeler arasında gezinme başlığıyla."""

from collections.abc import Callable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from pdf_reme.presentation.components.before_after_view import ViewMode
from pdf_reme.presentation.components.preview_panel import PreviewPanel
from pdf_reme.presentation.widgets.elided_label import ElidedLabel


class BatesPreviewPanel(PreviewPanel):
    # Belgenin listedeki sırası.
    document_selected = Signal(int)

    def __init__(
        self,
        icon_button: Callable,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(icon_button, parent)

        self.document_index = 0
        self.view.set_mode(ViewMode.AFTER)

        self.previous_document_button = icon_button(
            "fa5s.arrow-left",
            lambda: self.document_selected.emit(self.document_index - 1),
        )
        self.next_document_button = icon_button(
            "fa5s.arrow-right",
            lambda: self.document_selected.emit(self.document_index + 1),
        )
        self.document_label = ElidedLabel()
        self.document_label.setObjectName("opFieldLabel")

        self.document_bar = QWidget()
        row = QHBoxLayout(self.document_bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.document_label, 1)
        row.addWidget(self.previous_document_button)
        row.addWidget(self.next_document_button)
        self.document_bar.hide()

        self.layout().insertWidget(0, self.document_bar)

    def set_document(self, index: int, count: int, name: str) -> None:
        self.document_index = index
        self.document_bar.setVisible(count > 1)
        self.document_label.setText(f"{index + 1} / {count}  •  {name}")
        self.previous_document_button.setEnabled(index > 0)
        self.next_document_button.setEnabled(index < count - 1)

    def retranslate_ui(self) -> None:
        super().retranslate_ui()

        tr = self._language_manager.tr

        for button, key in (
            (self.previous_document_button, "bates.previous_document"),
            (self.next_document_button, "bates.next_document"),
        ):
            button.setToolTip(tr(key))
            button.setAccessibleName(tr(key))

        self.view.setAccessibleName(tr("bates.preview"))
        self.view.setAccessibleDescription(tr("bates.preview_keys"))

    def apply_theme(self) -> None:
        super().apply_theme()

        for button, icon_name in (
            (self.previous_document_button, "fa5s.arrow-left"),
            (self.next_document_button, "fa5s.arrow-right"),
        ):
            button.setIcon(self._theme_manager.control_icon(icon_name))
