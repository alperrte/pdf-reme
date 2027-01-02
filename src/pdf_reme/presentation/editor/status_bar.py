"""Alt çubuk: bulunulan sayfa, kayıt durumu, süren iş ve ipucu."""

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QPushButton

from pdf_reme.presentation.editor.controls import (
    Caption,
    announce,
    refresh_controls,
    tr,
    value_label,
)
from pdf_reme.presentation.editor.palette import tones
from pdf_reme.presentation.stylesheet import scaled_text

_HEIGHT = 30
_FIELD_WIDTH, _FIELD_HEIGHT = 44, 22
# Kısa süren işler gösterilmez.
_BUSY_DELAY_MS = 250


class StatusBar(QFrame):
    # Sıfırdan başlayan sayfa sırası.
    page_requested = Signal(int)
    cancel_requested = Signal()

    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("editorStatus")
        self._position, self._count = 0, 0
        self._is_changed = False
        self._busy_key = ""

        self.page = QLineEdit()
        self.page.setObjectName("editorPageField")
        self.page.returnPressed.connect(self._go)
        self.page.editingFinished.connect(self._show_position)
        self._total = value_label("editorSmall")
        self.state = value_label("editorSmall")
        self._busy = value_label("editorSmall")
        self._cancel = QPushButton()
        self._cancel.setObjectName("editorLink")
        self._cancel.clicked.connect(self.cancel_requested)
        self._hint = value_label("editorSmall")
        self._full_hint = ""
        self._zoom = value_label("editorSmall")

        row = QHBoxLayout(self)
        row.setContentsMargins(14, 0, 14, 0)
        row.setSpacing(6)
        row.addWidget(Caption("edit.status.page", "editorSmall"))
        row.addWidget(self.page)
        row.addWidget(self._total)
        row.addSpacing(12)
        row.addWidget(self.state)
        row.addWidget(self._busy)
        row.addWidget(self._cancel)
        row.addStretch()
        row.addWidget(self._hint)
        row.addSpacing(12)
        row.addWidget(self._zoom)

        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(_BUSY_DELAY_MS)
        self._delay.timeout.connect(lambda: self._show_busy(True))
        self._show_busy(False)
        self.refresh()

    def show_page(self, position: int, count: int) -> None:
        self._position, self._count = position, count
        self.page.setValidator(QIntValidator(1, count, self.page))
        self._total.setText(f"/ {count}")

        if not self.page.hasFocus():
            self._show_position()

    def show_changes(self, is_changed: bool) -> None:
        self._is_changed = is_changed
        text = tr("edit.status.unsaved" if is_changed else "edit.status.clean")
        self.state.setText(
            f'<span style="color:{tones().selection}">●</span>&nbsp; {text}'
            if is_changed
            else text
        )

    def show_hint(self, text: str) -> None:
        self._full_hint = text
        self._hint.setAccessibleName(text)
        self._fit_hint()

    def show_zoom(self, zoom: float) -> None:
        self._zoom.setText(tr("common.percent", value=round(zoom * 100)))

    def start_busy(self, text_key: str) -> None:
        self._busy_key = text_key
        self._busy.setText(tr(text_key))
        self._delay.start()

    def stop_busy(self) -> None:
        self._delay.stop()
        self._show_busy(False)

    def refresh(self) -> None:
        refresh_controls(self)
        self.setFixedHeight(scaled_text(_HEIGHT))
        self.page.setFixedSize(
            scaled_text(_FIELD_WIDTH), scaled_text(_FIELD_HEIGHT)
        )
        self.page.setAccessibleName(tr("edit.status.go_to_page"))
        self.page.setToolTip(tr("edit.status.go_to_page"))
        self._cancel.setText(tr("edit.cancel"))
        self.show_changes(self._is_changed)

        if self._busy_key:
            self._busy.setText(tr(self._busy_key))

    def minimumSizeHint(self) -> QSize:
        # Uzun ipucu dar pencereyi büyütmesin; sığdığı kadarı yazılır.
        return QSize(0, super().minimumSizeHint().height())

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Resize):
            self._fit_hint()

        return super().event(event)

    def _fit_hint(self) -> None:
        room = (
            self.width()
            - self.layout().sizeHint().width()
            + self._hint.sizeHint().width()
        )
        text = self._hint.fontMetrics().elidedText(
            self._full_hint, Qt.TextElideMode.ElideRight, max(room, 0)
        )

        if text != self._hint.text():
            self._hint.setText(text)
            self._hint.setToolTip(
                "" if text == self._full_hint else self._full_hint
            )

    def _show_busy(self, is_busy: bool) -> None:
        self._busy.setVisible(is_busy)
        self._cancel.setVisible(is_busy)
        self.state.setVisible(not is_busy)

        if is_busy:
            announce(self, self._busy.text())

    def _show_position(self) -> None:
        self.page.setText(str(self._position + 1))

    def _go(self) -> None:
        if self.page.hasAcceptableInput():
            self.page_requested.emit(int(self.page.text()) - 1)
