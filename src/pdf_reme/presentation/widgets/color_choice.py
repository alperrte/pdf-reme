"""Hazır renkler ve özel renk seçimi."""

import qtawesome as qta
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QColorDialog,
    QHBoxLayout,
    QWidget,
)

from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.widgets.focus_ring import DRAWS_OWN_FOCUS

Color = tuple[int, int, int]

_SWATCH_SIZE = 30
_DOT_MARGIN = 6
_RING_MARGIN = 2
_OUTLINE_ALPHA = 90
_ICON_SIZE = 16


class _Swatch(QAbstractButton):
    def __init__(self, color: Color | None) -> None:
        super().__init__()

        # None: henüz seçilmemiş özel renk.
        self.color = color
        self.setProperty(DRAWS_OWN_FOCUS, True)
        self.setCheckable(True)
        self.setFixedSize(_SWATCH_SIZE, _SWATCH_SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event) -> None:
        theme = get_theme_manager()
        area = QRectF(self.rect())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(1.0 if self.isEnabled() else 0.4)

        if self.isChecked() or self.hasFocus():
            width = 2 if self.isChecked() else 1
            painter.setPen(QPen(QColor(theme.accent_hex("blue")), width))
            painter.drawEllipse(
                area.adjusted(
                    _RING_MARGIN, _RING_MARGIN, -_RING_MARGIN, -_RING_MARGIN
                )
            )

        if self.color is None:
            icon = qta.icon("fa5s.palette", color=theme.icon_color())
            edge = (_SWATCH_SIZE - _ICON_SIZE) // 2
            icon.paint(painter, edge, edge, _ICON_SIZE, _ICON_SIZE)
        else:
            # Zeminle aynı renkteki nokta da seçilebilsin.
            outline = QColor(theme.icon_color())
            outline.setAlpha(_OUTLINE_ALPHA)
            painter.setPen(QPen(outline, 1))
            painter.setBrush(QColor(*self.color))
            painter.drawEllipse(
                area.adjusted(
                    _DOT_MARGIN, _DOT_MARGIN, -_DOT_MARGIN, -_DOT_MARGIN
                )
            )

        painter.end()


class ColorChoice(QWidget):
    changed = Signal()

    def __init__(self, presets: dict[str, Color]) -> None:
        super().__init__()

        self._presets = presets
        self._dialog_title = ""

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        group = QButtonGroup(self)
        self.buttons = {key: _Swatch(color) for key, color in presets.items()}
        self.custom_button = _Swatch(None)

        for button in self.buttons.values():
            button.clicked.connect(self.changed)

        self.custom_button.clicked.connect(self._pick_custom)

        for button in (*self.buttons.values(), self.custom_button):
            group.addButton(button)
            row.addWidget(button)

        row.addStretch(1)
        self.reset()

    def value(self) -> Color:
        return next(
            button.color
            for button in (*self.buttons.values(), self.custom_button)
            if button.isChecked()
        )

    def reset(self) -> None:
        """İlk hazır renge döner."""
        self.custom_button.color = None
        next(iter(self.buttons.values())).setChecked(True)
        self.custom_button.update()

    def set_texts(self, names: dict[str, str], custom: str) -> None:
        self._dialog_title = custom

        for key, button in self.buttons.items():
            button.setToolTip(names[key])
            button.setAccessibleName(names[key])

        self.custom_button.setToolTip(custom)
        self.custom_button.setAccessibleName(custom)

    def _pick_custom(self) -> None:
        current = self.custom_button.color
        color = QColorDialog.getColor(
            QColor(*current) if current else QColor(Qt.GlobalColor.black),
            self,
            self._dialog_title,
        )

        if color.isValid():
            self.custom_button.color = (
                color.red(),
                color.green(),
                color.blue(),
            )
            self.changed.emit()
        elif current is None:
            self.reset()
