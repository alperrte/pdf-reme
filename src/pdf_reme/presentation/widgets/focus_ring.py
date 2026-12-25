"""Klavyeyle gezinirken odaktaki öğeyi gösteren çerçeve."""

from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QLineEdit,
    QWidget,
)
from shiboken6 import isValid

from pdf_reme.presentation.theme import get_theme_manager

# Odağını kendisi gösteren özel öğeler bu özelliği taşır.
DRAWS_OWN_FOCUS = "drawsOwnFocus"

_KEYBOARD_FOCUS = Qt.WidgetAttribute.WA_KeyboardFocusChange
_OUTER_WIDTH = 2
_INNER_WIDTH = 1
_RADIUS = 8


class _Ring(QWidget):
    """Öğenin içine, üstüne çizilir; öğeyle birlikte taşınır ve silinir."""

    def __init__(self, target: QWidget) -> None:
        super().__init__(target)

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(target.rect())
        target.installEventFilter(self)
        self.raise_()
        self.show()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())

        return False

    def paintEvent(self, event) -> None:
        theme = get_theme_manager()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # İçteki ince çizgi, çerçeveyi aynı renkteki düğmede de ayırır.
        for color, width, inset in (
            (theme.accent_hex("blue"), _OUTER_WIDTH, _OUTER_WIDTH / 2),
            (
                theme.tokens()["window_bg"],
                _INNER_WIDTH,
                _OUTER_WIDTH + _INNER_WIDTH / 2,
            ),
        ):
            painter.setPen(QPen(QColor(str(color)), width))
            painter.drawRoundedRect(
                QRectF(self.rect()).adjusted(inset, inset, -inset, -inset),
                _RADIUS,
                _RADIUS,
            )

        painter.end()


class FocusRing(QObject):
    """Yalnızca klavye kullanılırken görünür; fareyle tıklamada çizilmez."""

    def __init__(self, app: QApplication, parent: QObject) -> None:
        super().__init__(parent)

        self._ring: _Ring | None = None
        app.focusChanged.connect(self._on_focus_changed)

    def _on_focus_changed(
        self, _old: QWidget | None, new: QWidget | None
    ) -> None:
        if self._ring is not None and isValid(self._ring):
            self._ring.hide()
            self._ring.deleteLater()

        shown = new is not None and _needs_ring(new) and _by_keyboard(new)
        self._ring = _Ring(new) if shown else None


def _needs_ring(widget: QWidget) -> bool:
    # Metin kutuları odağını kendi kenarlığıyla gösterir.
    return not (
        isinstance(widget, (QLineEdit, QAbstractSpinBox))
        or widget.property(DRAWS_OWN_FOCUS)
    )


def _by_keyboard(widget: QWidget) -> bool:
    """Qt bu bilgiyi pencerede tutar; klavyeyle açılan diyalog da sayılır."""
    window = widget.window()
    opener = window.parentWidget()

    return window.testAttribute(_KEYBOARD_FOCUS) or (
        opener is not None and opener.window().testAttribute(_KEYBOARD_FOCUS)
    )
