"""İyileştirme önizlemesi: öncesi ve sonrası karşılaştırması."""

from collections.abc import Callable

from PySide6.QtWidgets import QWidget

from pdf_reme.presentation.components.before_after_view import ViewMode
from pdf_reme.presentation.components.preview_panel import PreviewPanel
from pdf_reme.presentation.components.settings_widgets import checked_key


class EnhancePreviewPanel(PreviewPanel):
    def __init__(
        self,
        make_segment: Callable,
        icon_button: Callable,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(icon_button, parent)

        mode_field, mode_caption, self.mode_buttons = make_segment(
            tuple(mode.value for mode in ViewMode)
        )
        mode_caption.hide()

        for button in self.mode_buttons.values():
            button.clicked.connect(self._on_mode_changed)

        self.layout().insertWidget(0, mode_field)

    def _on_mode_changed(self) -> None:
        self.view.set_mode(ViewMode(checked_key(self.mode_buttons)))

    def retranslate_ui(self) -> None:
        super().retranslate_ui()

        tr = self._language_manager.tr

        for key, button in self.mode_buttons.items():
            button.setText(tr(f"enhance.view.{key}"))

        self.view.set_labels(
            tr("enhance.view.before_label"), tr("enhance.view.after_label")
        )
        self.view.setAccessibleName(tr("enhance.view.accessible"))
        self.view.setAccessibleDescription(tr("enhance.view.keys"))
