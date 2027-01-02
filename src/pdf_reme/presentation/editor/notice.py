"""Belgenin altında kısa süre görünen, işi durdurmayan bildirim."""

from collections.abc import Sequence

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QWidget

from pdf_reme.presentation.editor.controls import (
    Action,
    ToolButton,
    announce,
    repolish,
    tr,
    value_label,
)

_SHOWN_MS = 6_000
# Düğmesi olan bildirime uzanmak zaman alır.
_SHOWN_WITH_ACTIONS_MS = 15_000
_MARGIN = 16
_WIDEST = 560


class Notice(QFrame):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)

        self.setObjectName("editorNotice")
        self._text = value_label("editorNoticeText", wraps=True)
        self._buttons: list[QPushButton] = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._expire)

        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(14, 6, 6, 6)
        self._row.setSpacing(6)
        self._row.addWidget(self._text, 1)
        self._row.addWidget(
            ToolButton("fa5s.times", "edit.notice.close", self.hide)
        )
        parent.installEventFilter(self)
        self.hide()

    @property
    def text(self) -> str:
        return self._text.text() if self.isVisibleTo(self.parent()) else ""

    @property
    def is_warning(self) -> bool:
        return bool(self.property("warning"))

    def show_text(
        self,
        text: str,
        actions: Sequence[tuple[str, Action]] = (),
        *,
        is_warning: bool = False,
    ) -> None:
        for button in self._buttons:
            self._row.removeWidget(button)
            button.deleteLater()

        self._buttons = []
        self.setProperty("warning", is_warning)
        repolish(self)
        repolish(self._text)
        self._text.setText(text)

        for index, (key, run) in enumerate(actions):
            button = QPushButton(tr(key))
            button.setObjectName("editorNoticeButton")
            button.clicked.connect(lambda _=False, run=run: run())
            self._row.insertWidget(1 + index, button)
            self._buttons.append(button)

        self.show()
        self._place()
        self.raise_()
        self._timer.start(
            _SHOWN_WITH_ACTIONS_MS if actions else _SHOWN_MS
        )
        announce(self, text, is_urgent=is_warning)

    def enterEvent(self, _event: object) -> None:
        self._timer.stop()

    def leaveEvent(self, _event: object) -> None:
        self._timer.start(_SHOWN_MS)

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize and self.isVisible():
            self._place()

        return super().eventFilter(watched, event)

    def _expire(self) -> None:
        # Klavyeyle düğmesine gelinmiş bildirim elin altından kaybolmaz.
        if self.isAncestorOf(self.window().focusWidget()):
            self._timer.start(_SHOWN_MS)
        else:
            self.hide()

    def _place(self) -> None:
        room = self.parentWidget()
        margins = self._row.contentsMargins()
        wanted = (
            self._text.fontMetrics().horizontalAdvance(self._text.text())
            + sum(button.sizeHint().width() + 6 for button in self._buttons)
            + margins.left()
            + margins.right()
            + 60
        )
        width = min(wanted, _WIDEST, room.width() - 2 * _MARGIN)
        self.setFixedWidth(width)
        self._row.activate()
        height = max(
            self._row.heightForWidth(width), self._row.sizeHint().height()
        )
        self.resize(width, height)
        self.move(
            (room.width() - width) // 2, room.height() - height - _MARGIN
        )
