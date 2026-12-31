"""Sağdaki metin özellikleri: belgedeki seçili metin ve eklenen metin aynı
paneli kullanır."""

from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QColorDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.application.editing.new_text import FontFamily, TextAlignment
from pdf_reme.presentation.editor.controls import (
    Caption,
    Choice,
    PushButton,
    ToolButton,
    panel_head,
    refresh_controls,
    scrolling,
    separator,
    tool_height,
    tr,
    value_label,
)
from pdf_reme.presentation.editor.palette import tones
from pdf_reme.presentation.editor.text_lines import FAMILY_NAMES
from pdf_reme.presentation.stylesheet import scaled_text

_PANEL_WIDTH = 284
SIZE_MIN, SIZE_MAX = 1, 400
_SIZE_WIDTH = 76
_CHIP = 32
_ALIGNMENTS = {
    TextAlignment.LEFT: ("fa5s.align-left", "edit.text.align_left"),
    TextAlignment.CENTER: ("fa5s.align-center", "edit.text.align_center"),
    TextAlignment.RIGHT: ("fa5s.align-right", "edit.text.align_right"),
}


def panel_width() -> int:
    """Sağ panellerin genişliği; yazı büyüdükçe genişler."""
    return scaled_text(_PANEL_WIDTH)


@dataclass(frozen=True)
class TextPanelView:
    """Panelde gösterilen her şey."""

    size: float
    color: str
    is_bold: bool = False
    is_italic: bool = False
    # Belgedeki yazı tipi kullanılıyorsa None.
    family: FontFamily | None = None
    # Belgedeki yazı tipinin adı; eklenen metinde None.
    document_font: str | None = None
    # Yalnızca eklenen metin hizalanabilir.
    alignment: TextAlignment | None = None
    message: str = ""
    # Satırın devamı yeni metne göre kayacak mı?
    moves_rest: bool = False
    is_editable: bool = True
    is_drafting: bool = False
    can_apply: bool = False


class TextPanel(QFrame):
    # TextFormat veya eklenen metin alanının adı ve yeni değeri.
    changed = Signal(str, object)
    apply_requested = Signal()
    cancel_requested = Signal()
    delete_requested = Signal()
    close_requested = Signal()

    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("editorPanel")
        self._view: TextPanelView | None = None

        self._title = value_label("editorHead")
        self._document_font = value_label(wraps=True)
        self._family = Choice()
        self._size = _SizeBox()
        self._color = QPushButton()
        self._color.setObjectName("editorSwatch")
        self._color.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bold = ToolButton(
            "fa5s.bold", "edit.text.bold", is_checkable=True
        )
        self._italic = ToolButton(
            "fa5s.italic", "edit.text.italic", is_checkable=True
        )
        self._alignments = {
            alignment: ToolButton(icon, key, is_checkable=True)
            for alignment, (icon, key) in _ALIGNMENTS.items()
        }
        self._message = value_label("editorNote", wraps=True)
        self._rest = value_label("editorSmall", wraps=True)
        self._delete = ToolButton(
            "fa5s.trash-alt",
            "edit.text.delete",
            self.delete_requested.emit,
            is_labelled=True,
            is_danger=True,
        )
        self._cancel = PushButton(
            "edit.cancel", self.cancel_requested.emit
        )
        self._apply = PushButton(
            "edit.text.apply", self.apply_requested.emit, is_primary=True
        )

        self._build()
        self._connect()
        self.refresh()

    def show_view(self, view: TextPanelView) -> None:
        self._view = view
        is_added = view.alignment is not None
        fields = (self._family, self._size)

        for field in fields:
            field.blockSignals(True)

        if (self._family.itemData(0) is None) is is_added:
            self._fill_families()

        self._family.setCurrentIndex(self._family.findData(view.family))
        self._size.setValue(view.size)

        for field in fields:
            field.blockSignals(False)

        self._title.setText(
            tr("edit.text.new_title" if is_added else "edit.text.title")
        )
        self._document_font.setText(
            view.document_font or tr("edit.text.font_unknown")
        )
        self._bold.setChecked(view.is_bold)
        self._italic.setChecked(view.is_italic)

        for alignment, button in self._alignments.items():
            button.setChecked(alignment is view.alignment)

        self._show_color(view.color)
        self._message.setText(view.message)
        self._message.setVisible(bool(view.message))
        self._rest.setVisible(view.moves_rest)
        self._apply.setEnabled(view.can_apply)

        for widget in (
            self._family,
            self._size,
            self._color,
            self._bold,
            self._italic,
        ):
            widget.setEnabled(view.is_editable)

        for widget in self._only_document:
            widget.setVisible(not is_added)

        for widget in self._only_added:
            widget.setVisible(is_added)

        self._start_hint.setVisible(view.is_editable and not view.is_drafting)
        self._buttons.setVisible(view.is_drafting)

    def refresh(self) -> None:
        """Dil, tema veya yazı boyutu değişince."""
        self.setFixedWidth(panel_width())
        refresh_controls(self)
        self._size.setFixedSize(_SIZE_WIDTH, tool_height())
        self._color.setFixedHeight(tool_height())
        self._size.setAccessibleName(tr("edit.text.size"))
        self._size.setSuffix(" " + tr("edit.text.points"))
        self._color.setToolTip(tr("edit.text.color"))
        self._family.setAccessibleName(tr("edit.text.family"))
        self._rest.setText(
            f'<span style="color:{tones().selection}">- - -</span>&nbsp; '
            + tr("edit.text.moves_rest")
        )
        self._fill_families()

        if self._view:
            self.show_view(self._view)

    def _build(self) -> None:
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(16, 0, 16, 8)
        column.setSpacing(0)

        document_font = QWidget()
        inner = QVBoxLayout(document_font)
        inner.setContentsMargins(0, 0, 0, 14)
        inner.setSpacing(4)
        inner.addWidget(Caption("edit.text.document_font"))
        inner.addWidget(self._document_font)
        column.addWidget(document_font)

        _add_row(column, "edit.text.family", self._family)
        _add_row(column, "edit.text.size_and_color", self._size, self._color)

        style_label = Caption("edit.text.style")
        added_label = Caption("edit.text.style_and_alignment")
        column.addWidget(style_label)
        column.addWidget(added_label)
        column.addSpacing(5)
        styles = QHBoxLayout()
        styles.setSpacing(6)
        divider = separator(height=20)

        for widget in (
            self._bold,
            self._italic,
            divider,
            *self._alignments.values(),
        ):
            styles.addWidget(widget)

        styles.addStretch()
        column.addLayout(styles)
        column.addSpacing(14)
        column.addWidget(separator())
        column.addSpacing(14)
        column.addWidget(self._message)
        column.addSpacing(8)
        column.addWidget(self._rest)
        column.addSpacing(8)

        placement = Caption(
            "edit.text.document_placement", "editorSmall", wraps=True
        )
        moving = Caption("edit.text.moving", "editorSmall", wraps=True)
        self._start_hint = Caption(
            "edit.text.start_hint", "editorSmall", wraps=True
        )
        column.addWidget(placement)
        column.addWidget(moving)
        column.addSpacing(12)
        column.addWidget(self._start_hint)
        column.addWidget(self._delete, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch()

        self._only_document = (document_font, style_label, placement)
        self._only_added = (
            added_label,
            divider,
            *self._alignments.values(),
            moving,
            self._delete,
        )

        self._buttons = QWidget()
        buttons = QHBoxLayout(self._buttons)
        buttons.setContentsMargins(16, 8, 16, 14)
        buttons.setSpacing(8)
        buttons.addWidget(self._cancel, 1)
        buttons.addWidget(self._apply, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(
            panel_head(
                self._title,
                ToolButton(
                    "fa5s.angle-double-right",
                    "edit.panel.collapse",
                    self.close_requested.emit,
                ),
            )
        )
        layout.addWidget(scrolling(body), 1)
        layout.addWidget(self._buttons)

    def _connect(self) -> None:
        self._family.activated.connect(
            lambda _: self.changed.emit("family", self._family.currentData())
        )
        self._size.valueChanged.connect(
            lambda size: self.changed.emit("size", size)
        )
        self._color.clicked.connect(self._choose_color)
        self._bold.clicked.connect(
            lambda is_on: self.changed.emit("is_bold", is_on)
        )
        self._italic.clicked.connect(
            lambda is_on: self.changed.emit("is_italic", is_on)
        )

        for alignment, button in self._alignments.items():
            button.clicked.connect(
                lambda _, alignment=alignment: self.changed.emit(
                    "alignment", alignment
                )
            )

    def _fill_families(self) -> None:
        is_added = bool(self._view and self._view.alignment)
        self._family.blockSignals(True)
        self._family.clear()

        if not is_added:
            self._family.addItem(tr("edit.text.document_font"), None)

        for family, name in FAMILY_NAMES.items():
            self._family.addItem(name, family)

        self._family.blockSignals(False)

    def _choose_color(self) -> None:
        color = QColorDialog.getColor(
            QColor(self._view.color), self, tr("edit.text.color")
        )

        if color.isValid():
            self.changed.emit("color", color.name().upper())

    def _show_color(self, color: str) -> None:
        chip = QPixmap(_CHIP, _CHIP)
        chip.fill(Qt.GlobalColor.transparent)
        painter = QPainter(chip)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(tones().muted), 2))
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(2, 2, _CHIP - 4, _CHIP - 4, 7, 7)
        painter.end()
        self._color.setIcon(QIcon(chip))
        self._color.setText(f"  {color}")
        self._color.setAccessibleName(f"{tr('edit.text.color')}: {color}")


class _SizeBox(QDoubleSpinBox):
    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("editorField")
        self.setRange(SIZE_MIN, SIZE_MAX)
        self.setDecimals(1)
        self.setButtonSymbols(self.ButtonSymbols.NoButtons)
        # Yazılırken her rakam ayrı bir boyut sayılmaz.
        self.setKeyboardTracking(False)

    def textFromValue(self, value: float) -> str:
        return self.locale().toString(value, "g", 4)

    def wheelEvent(self, event: object) -> None:
        # Paneli kaydırırken boyut değişmesin.
        event.ignore()


def _add_row(column: QVBoxLayout, key: str, *widgets: QWidget) -> None:
    column.addWidget(Caption(key))
    column.addSpacing(5)
    row = QHBoxLayout()
    row.setSpacing(6)

    for widget in widgets:
        row.addWidget(widget, 1)

    column.addLayout(row)
    column.addSpacing(14)
