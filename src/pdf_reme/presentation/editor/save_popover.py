"""Farklı kaydet: yeni PDF'in adı ve yeri, düğmenin hemen altında."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.presentation.editor.controls import (
    Caption,
    MessageLabel,
    PushButton,
    refresh_controls,
    tr,
)
from pdf_reme.presentation.stylesheet import scaled_text

_WIDTH = 348
_RIGHT_MARGIN = 12
_GAP = 6
_FIELD_HEIGHT = 36


class SavePopover(QFrame):
    # Ad ve klasör; klasör None ise uygulama kütüphanesi.
    save_requested = Signal(str, object)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)

        self.setObjectName("editorPopover")
        self.setFixedWidth(_WIDTH)
        self._folder: Path | None = None

        self.name = QLineEdit()
        self.name.setObjectName("editorField")
        self.name.returnPressed.connect(self._submit)
        self._library = QRadioButton()
        self._other = QRadioButton()
        self._error = MessageLabel()
        self._warning = MessageLabel()

        for button in (self._library, self._other):
            button.setObjectName("editorRadio")

        self._library.setChecked(True)
        self._other.clicked.connect(self._choose_folder)
        self._library.clicked.connect(lambda: self._error.show_message(""))

        column = QVBoxLayout(self)
        column.setContentsMargins(18, 14, 18, 16)
        column.setSpacing(0)

        for item, gap in (
            (Caption("edit.save.title", "editorHead"), 12),
            (Caption("edit.save.name"), 5),
            (self.name, 14),
            (Caption("edit.save.place"), 6),
            (self._library, 6),
            (self._other, 12),
            (self._warning, 8),
            (self._error, 8),
            (Caption("edit.save.promise", "editorSmall", wraps=True), 14),
        ):
            column.addWidget(item)
            column.addSpacing(gap)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(PushButton("edit.cancel", self.dismiss), 1)
        buttons.addWidget(
            PushButton("edit.save.confirm", self._submit, is_primary=True), 1
        )
        column.addLayout(buttons)
        self.refresh()
        self.hide()

    def open(self, name: str) -> None:
        self._error.show_message("")
        self.name.setText(name)
        self.reopen()
        self.name.selectAll()

    def reopen(self) -> None:
        """Girilenleri koruyarak gösterir."""
        self.show()
        self.place()
        self.raise_()
        self.name.setFocus(Qt.FocusReason.PopupFocusReason)

    def dismiss(self) -> None:
        self.hide()
        self.parentWidget().view.setFocus()

    def warn(self, message: str) -> None:
        """Her kayıttan önce görünen uyarı; boşsa gizlenir."""
        self._warning.show_message(message)
        self.place()

    def show_error(self, message: str) -> None:
        self._error.show_message(message)
        self.reopen()

    def place(self) -> None:
        # adjustSize, alt satıra geçen metnin yüksekliğini saymaz.
        self.resize(_WIDTH, self.heightForWidth(_WIDTH))
        bar = self.parentWidget().toolbar
        self.move(
            self.parentWidget().width() - self.width() - _RIGHT_MARGIN,
            bar.height() + _GAP,
        )

    def refresh(self) -> None:
        refresh_controls(self)
        self.name.setFixedHeight(scaled_text(_FIELD_HEIGHT))
        self.name.setAccessibleName(tr("edit.save.name"))
        self._library.setText(tr("edit.save.library"))
        self._show_folder()

    def _show_folder(self) -> None:
        text = (
            tr("edit.save.folder", folder=self._folder.name or self._folder)
            if self._folder
            else tr("edit.save.other_folder")
        )
        self._other.setText(text)
        self._other.setToolTip(str(self._folder or ""))

    def _choose_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            tr("edit.save.choose_folder"),
            str(self._folder or ""),
        )

        if chosen:
            self._folder = Path(chosen)
            self._error.show_message("")
        elif self._folder is None:
            self._library.setChecked(True)

        self._show_folder()

    def _submit(self) -> None:
        name = self.name.text().strip()

        if not name:
            self.show_error(tr("edit.save.name_missing"))
            return

        self.dismiss()
        self.save_requested.emit(
            name, self._folder if self._other.isChecked() else None
        )
