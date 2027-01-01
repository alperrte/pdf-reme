"""Editörün klavye kısayollarını gösteren pencere."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.presentation.editor.controls import scrolling, tr
from pdf_reme.presentation.editor.shortcuts import GROUPS, keys_of
from pdf_reme.presentation.stylesheet import scaled_text
from pdf_reme.presentation.widgets.app_dialog import CardDialog

_WIDTH = 520
_LIST_HEIGHT = 420
# Kartın dışında kalan başlık, düğme ve gölge.
_OTHER_HEIGHT = 230
_LEAST_HEIGHT = 120


class ShortcutsWindow(CardDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, scaled_text(_WIDTH))

        title = QLabel(tr("edit.keys.title"))
        title.setObjectName("appDialogTitle")
        self.setWindowTitle(title.text())
        self.setAccessibleName(title.text())

        area = scrolling(self._table())
        area.setAccessibleName(title.text())
        # Liste klavyeyle de kaydırılabilsin.
        area.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        room = parent.window().height() - scaled_text(_OTHER_HEIGHT)
        area.setFixedHeight(
            max(_LEAST_HEIGHT, min(scaled_text(_LIST_HEIGHT), room))
        )

        close = QPushButton(tr("common.close"))
        close.setObjectName("appDialogCancelButton")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.accept)

        column = QVBoxLayout(self._card)
        column.setContentsMargins(28, 24, 20, 22)
        column.setSpacing(14)
        column.addWidget(title)
        column.addWidget(area)
        column.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self._cover_parent()
        area.setFocus()

    def _table(self) -> QWidget:
        body = QWidget()
        grid = QGridLayout(body)
        grid.setContentsMargins(0, 0, 12, 0)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(0, 1)
        row = 0

        for group, commands in GROUPS.items():
            head = QLabel(tr(f"edit.keys.{group}"))
            head.setObjectName("editorHead")

            if row:
                grid.setRowMinimumHeight(row, scaled_text(10))

            grid.addWidget(head, row + 1, 0, 1, 2)
            row += 2

            for command in commands:
                name = QLabel(tr(f"edit.keys.{command.value}"))
                name.setObjectName("editorSmall")
                name.setWordWrap(True)
                keys = QLabel(f" {tr('edit.keys.or')} ".join(keys_of(command)))
                keys.setObjectName("editorKeys")
                # Ekran okuyucu tuşları adıyla birlikte söyler.
                keys.setAccessibleName(f"{name.text()}: {keys.text()}")
                grid.addWidget(name, row, 0)
                grid.addWidget(keys, row, 1, Qt.AlignmentFlag.AlignRight)
                row += 1

        return body
