"""Belgede arama çubuğu ve sonuç listesi."""

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QPersistentModelIndex,
    QRect,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.application.document_layout.text_search import SearchQuery
from pdf_reme.presentation.editor.controls import (
    Caption,
    MessageLabel,
    ToolButton,
    announce,
    panel_head,
    refresh_controls,
    separator,
    tool_height,
    tr,
    value_label,
)
from pdf_reme.presentation.editor.document_search import (
    DocumentSearch,
    Match,
    SearchStatus,
)
from pdf_reme.presentation.editor.document_state import DocumentState
from pdf_reme.presentation.editor.palette import tones
from pdf_reme.presentation.editor.shortcuts import Command, key_label
from pdf_reme.presentation.editor.text_panel import panel_width
from pdf_reme.presentation.stylesheet import scaled_text

# Yazarken her harfte yeniden aranmaz.
_TYPING_DELAY_MS = 150
_QUERY_LENGTH = 200
_FIELD_WIDTH = 320
# Yazıyla büyümez: en büyük yazıda, sonuç listesi açıkken pencereyi
# genişletirdi.
_LEAST_FIELD_WIDTH = 120
_COUNT_WIDTH = 104
_PROGRESS_HEIGHT = 2
_ROW_PADDING = 8
_ROW_MARGIN = 14

_Index = QModelIndex | QPersistentModelIndex
_NO_PARENT = QModelIndex()


class _QueryField(QLineEdit):
    step_requested = Signal(int)

    def keyPressEvent(self, event: object) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            is_back = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            self.step_requested.emit(-1 if is_back else 1)
        else:
            super().keyPressEvent(event)


class SearchBar(QFrame):
    """Belgenin üstündeki satır; belgeyi örtmez."""

    close_requested = Signal()
    list_toggled = Signal()

    def __init__(
        self, search: DocumentSearch, state: DocumentState
    ) -> None:
        super().__init__()

        self.setObjectName("editorBar")
        self._search = search
        self._restriction = (
            None if state.can_read_text else state.text_restriction
        )

        self.field = _QueryField()
        self.field.setObjectName("editorField")
        self.field.setMaxLength(_QUERY_LENGTH)
        self.field.textEdited.connect(lambda: self._typing.start())
        self.field.step_requested.connect(self.step)
        self._count = value_label("editorSmall")
        self._previous = ToolButton(
            "fa5s.chevron-up",
            "edit.search.previous",
            lambda: self.step(-1),
            shortcut=key_label(Command.FIND_PREVIOUS),
        )
        self._next = ToolButton(
            "fa5s.chevron-down",
            "edit.search.next",
            lambda: self.step(1),
            shortcut=key_label(Command.FIND_NEXT),
        )
        self._case = ToolButton(
            "fa5s.font",
            "edit.search.match_case",
            self._apply,
            is_checkable=True,
        )
        self._whole = ToolButton(
            "fa5s.text-width",
            "edit.search.whole_word",
            self._apply,
            is_checkable=True,
        )
        self.list_button = ToolButton(
            "fa5s.list-ul",
            "edit.search.list",
            self.list_toggled.emit,
            is_checkable=True,
        )
        self._note = MessageLabel()

        row = QHBoxLayout()
        row.setSpacing(3)
        row.addWidget(self.field, 1)
        row.addSpacing(6)
        row.addWidget(self._count)
        row.addWidget(self._previous)
        row.addWidget(self._next)
        row.addSpacing(4)
        row.addWidget(separator(height=20))
        row.addSpacing(4)
        row.addWidget(self._case)
        row.addWidget(self._whole)
        row.addWidget(self.list_button)
        row.addStretch()
        row.addWidget(
            ToolButton(
                "fa5s.times",
                "edit.search.close",
                self.close_requested.emit,
                shortcut=key_label(Command.ESCAPE),
            )
        )
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 6, 10, 7)
        column.setSpacing(6)
        column.addLayout(row)
        column.addWidget(self._note)

        self._typing = QTimer(self)
        self._typing.setSingleShot(True)
        self._typing.setInterval(_TYPING_DELAY_MS)
        self._typing.timeout.connect(self._apply)
        search.changed.connect(self._show_results)

        # Metni hiç okunamayan belgede arama nedeni söylenir.
        for control in (self.field, self._case, self._whole):
            control.setEnabled(state.can_read_text)

        self.refresh()

    def start(self, text: str) -> None:
        """Arama kutusuna geçer; `text` verilirse aranır."""
        if text:
            self.field.setText(text[:_QUERY_LENGTH])
            self._apply()

        self.field.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.field.selectAll()

    def step(self, direction: int) -> None:
        # Yazılan daha aranmadıysa Enter önce onu arar.
        if self._typing.isActive():
            searched = self._search.query
            self._apply()

            if self._search.query != searched:
                return

        self._search.step(direction)

    def refresh(self) -> None:
        refresh_controls(self)
        self.field.setMinimumWidth(_LEAST_FIELD_WIDTH)
        self.field.setMaximumWidth(scaled_text(_FIELD_WIDTH))
        self.field.setFixedHeight(tool_height())
        self.field.setPlaceholderText(tr("edit.search.placeholder"))
        self.field.setAccessibleName(tr("edit.search.title"))
        self._count.setMinimumWidth(scaled_text(_COUNT_WIDTH))
        self._show_results()

    def _apply(self) -> None:
        self._typing.stop()
        self._search.search(
            SearchQuery(
                self.field.text(),
                match_case=self._case.isChecked(),
                whole_word=self._whole.isChecked(),
            )
        )

    def _show_results(self) -> None:
        has_matches = bool(self._search.matches)
        self._previous.setEnabled(has_matches)
        self._next.setEnabled(has_matches)
        self.list_button.setEnabled(has_matches)
        count = self._count_text()

        if count != self._count.text():
            self._count.setText(count)
            self.field.setAccessibleDescription(count)
            announce(self.field, count)

        note = self._note_text()
        # Sonuç varsa okunamayan sayfalar yalnızca sayacın ipucundadır.
        self._count.setToolTip(note)
        self._note.show_message("" if has_matches else note)
        self.update()

    def _count_text(self) -> str:
        search = self._search

        if search.status is SearchStatus.IDLE:
            return ""

        if not search.matches:
            return tr(
                "edit.search.searching"
                if search.status is SearchStatus.SEARCHING
                else "edit.search.none"
            )

        total = (
            tr("edit.search.most")
            if search.is_full
            else str(len(search.matches))
        )
        index = search.active_index

        return f"{'–' if index is None else index + 1} / {total}"

    def _note_text(self) -> str:
        search = self._search

        if self._restriction is not None:
            return tr(f"edit.search.restricted_{self._restriction.value}")

        if search.status is not SearchStatus.DONE:
            return ""

        if not search.has_text:
            return tr("edit.search.no_text")

        if search.incomplete_pages:
            return tr(
                "edit.search.incomplete", count=search.incomplete_pages
            )

        return ""

    def paintEvent(self, event: object) -> None:
        super().paintEvent(event)

        if self._search.status is not SearchStatus.SEARCHING:
            return

        done = self._search.searched_pages / self._search.page_count
        QPainter(self).fillRect(
            0,
            self.height() - _PROGRESS_HEIGHT,
            round(self.width() * done),
            _PROGRESS_HEIGHT,
            QColor(tones().selection),
        )


class SearchResults(QFrame):
    """Bütün geçişler, çevrelerindeki metinle."""

    close_requested = Signal()

    def __init__(self, search: DocumentSearch) -> None:
        super().__init__()

        self.setObjectName("editorPanel")
        self._search = search
        self._model = _ResultModel(search, self)
        self.list = QListView()
        self.list.setObjectName("editorPageStrip")
        self.list.setModel(self._model)
        self.list.setItemDelegate(_ResultDelegate(search, self.list))
        # Binlerce satırın boyu tek tek sorulmaz.
        self.list.setUniformItemSizes(True)
        self.list.setMouseTracking(True)
        self.list.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.list.clicked.connect(self._choose)
        self.list.activated.connect(self._choose)

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(
            panel_head(
                Caption("edit.search.list", "editorHead"),
                ToolButton(
                    "fa5s.times",
                    "edit.panel.collapse",
                    self.close_requested.emit,
                ),
            )
        )
        column.addWidget(separator())
        column.addWidget(self.list, 1)
        search.changed.connect(self._show_results)
        self.refresh()

    def refresh(self) -> None:
        refresh_controls(self)
        self.setFixedWidth(panel_width())
        self.list.setAccessibleName(tr("edit.search.list"))
        self.list.doItemsLayout()

    def showEvent(self, event: object) -> None:
        super().showEvent(event)
        self._show_results()

    def _show_results(self) -> None:
        if not self.isVisible():
            return

        offset = self.list.verticalScrollBar().value()

        if self._model.update_matches():
            self.list.verticalScrollBar().setValue(offset)

        index = self._search.active_index

        if index is None:
            return

        with QSignalBlocker(self.list.selectionModel()):
            self.list.setCurrentIndex(self._model.index(index))

        self.list.viewport().update()

    def _choose(self, index: QModelIndex) -> None:
        self._search.choose(self._model.matches[index.row()])


class _ResultModel(QAbstractListModel):
    def __init__(self, search: DocumentSearch, parent: QWidget) -> None:
        super().__init__(parent)

        self._search = search
        # Listede görünenler; süren aramada yenileri araya girebilir.
        self.matches: list[Match] = []

    def update_matches(self) -> bool:
        matches = self._search.matches

        if matches is self.matches:
            return False

        self.beginResetModel()
        self.matches = matches
        self.endResetModel()

        return True

    def match_at(self, row: int) -> Match | None:
        """Belge değiştikten sonra, liste yenilenmeden sorulabilir."""
        return (
            self.matches[row]
            if self.matches is self._search.matches
            else None
        )

    def rowCount(self, parent: _Index = _NO_PARENT) -> int:
        return 0 if parent.isValid() else len(self.matches)

    def data(
        self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        match = self.match_at(index.row())

        if match is None or role not in (
            Qt.ItemDataRole.DisplayRole,
            Qt.ItemDataRole.AccessibleTextRole,
        ):
            return None

        found = self._search.snippet(match)

        return (
            f"{_page_label(self._search, match)}: "
            f"{found.before}{found.match}{found.after}"
        )


class _ResultDelegate(QStyledItemDelegate):
    """Üstte sayfa, altında geçişi kalın yazılmış metin."""

    def __init__(self, search: DocumentSearch, view: QListView) -> None:
        super().__init__(view)

        self._search = search

    def sizeHint(self, option: object, _index: _Index) -> QSize:
        return QSize(
            0, 2 * QFontMetrics(option.font).height() + 2 * _ROW_PADDING
        )

    def paint(
        self, painter: QPainter, option: object, index: _Index
    ) -> None:
        match = index.model().match_at(index.row())

        if match is None:
            return

        shades = tones()
        is_active = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.save()

        if is_active or option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(
                option.rect,
                QColor(shades.active if is_active else shades.hover),
            )

        if is_active:
            painter.fillRect(
                QRect(option.rect.topLeft(), QSize(3, option.rect.height())),
                QColor(shades.selection),
            )

        area = option.rect.adjusted(
            _ROW_MARGIN, _ROW_PADDING, -_ROW_MARGIN, -_ROW_PADDING
        )
        painter.setFont(option.font)
        painter.setPen(QColor(shades.muted))
        painter.drawText(
            area,
            Qt.AlignmentFlag.AlignTop,
            _page_label(self._search, match),
        )
        self._paint_snippet(painter, option.font, area, match)
        painter.restore()

    def _paint_snippet(
        self, painter: QPainter, font: QFont, area: QRect, match: Match
    ) -> None:
        bold = QFont(font)
        bold.setBold(True)
        found = self._search.snippet(match)
        plain_size, bold_size = QFontMetrics(font), QFontMetrics(bold)
        room = area.width()
        # Geçiş her zaman görünür; önündeki metin en çok üçte bir yer tutar.
        before = plain_size.elidedText(
            found.before, Qt.TextElideMode.ElideLeft, room // 3
        )
        left = area.left()
        painter.setPen(QColor(tones().text))

        for text, used, metrics in (
            (before, font, plain_size),
            (found.match, bold, bold_size),
            (found.after, font, plain_size),
        ):
            shown = metrics.elidedText(
                text,
                Qt.TextElideMode.ElideRight,
                max(0, area.right() - left),
            )
            painter.setFont(used)
            painter.drawText(
                QRect(left, area.top(), area.right() - left, area.height()),
                Qt.AlignmentFlag.AlignBottom,
                shown,
            )
            left += metrics.horizontalAdvance(shown)


def _page_label(search: DocumentSearch, match: Match) -> str:
    return tr("edit.search.page", number=search.position_of(match) + 1)
