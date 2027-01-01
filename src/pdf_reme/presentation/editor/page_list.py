"""Sayfa listesi: soldaki şerit ve sayfa düzenleme ızgarası aynı modeli ve
aynı seçimi gösterir."""

from collections.abc import Iterable

from PySide6.QtCore import (
    QAbstractListModel,
    QItemSelection,
    QItemSelectionModel,
    QMimeData,
    QModelIndex,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from pdf_reme.application.editing.pages import PageId, SessionPage
from pdf_reme.presentation.editor.controls import tr
from pdf_reme.presentation.editor.document_state import (
    DocumentState,
    position_note,
)
from pdf_reme.presentation.editor.page_images import PageImages
from pdf_reme.presentation.editor.page_requests import PageRequests
from pdf_reme.presentation.editor.palette import PAPER, tones
from pdf_reme.presentation.stylesheet import scaled_text
from pdf_reme.presentation.widgets.focus_ring import DRAWS_OWN_FOCUS

_MIME_TYPE = "application/x-pdf-reme-pages"
_PADDING = 8
_CAPTION_GAP = 18
_NOTE_GAP = 8
_BAR_WIDTH = 3
_RADIUS = 8
_MARK_RADIUS = 9
_NO_PARENT = QModelIndex()


def note_text(page: SessionPage, position: int) -> str:
    note = position_note(page, position)

    return tr(note[0], page=note[1]) if note else ""


class PageModel(QAbstractListModel):
    def __init__(self, parent: object = None) -> None:
        super().__init__(parent)

        self.state: DocumentState | None = None

    def set_state(self, state: DocumentState | None) -> None:
        if state and self.state and state.order == self.state.order:
            self.state = state
            self.dataChanged.emit(
                self.index(0), self.index(state.page_count - 1)
            )
            return

        self.beginResetModel()
        self.state = state
        self.endResetModel()

    def page_at(self, index: QModelIndex) -> SessionPage:
        return self.state.page_at(index.row())

    def rowCount(self, parent: QModelIndex = _NO_PARENT) -> int:
        if parent.isValid() or self.state is None:
            return 0

        return self.state.page_count

    def data(self, index: QModelIndex, role: int = 0) -> object:
        if not index.isValid():
            return None

        if role == Qt.ItemDataRole.DisplayRole:
            return str(index.row() + 1)

        if role in (
            Qt.ItemDataRole.ToolTipRole,
            Qt.ItemDataRole.AccessibleTextRole,
        ):
            page = self.page_at(index)
            text = tr(
                "edit.page_indicator",
                current=index.row() + 1,
                total=self.state.page_count,
            )
            note = note_text(page, index.row())
            source = page.origin.source_name

            return ", ".join(part for part in (text, note, source) if part)

        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.ItemIsDropEnabled

        return (
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsDragEnabled
        )

    def supportedDropActions(self) -> Qt.DropAction:
        return Qt.DropAction.MoveAction

    def mimeTypes(self) -> list[str]:
        return [_MIME_TYPE]

    def mimeData(self, _indexes: Iterable[QModelIndex]) -> QMimeData:
        # Taşınan sayfalar seçili olanlardır.
        data = QMimeData()
        data.setData(_MIME_TYPE, b"pages")

        return data


class PageList(QListView):
    # Sayfalar bu sıradaki sayfanın önüne bırakıldı.
    pages_dropped = Signal(int)
    page_opened = Signal(int)
    delete_requested = Signal()
    menu_requested = Signal(QPoint)
    # Ctrl ile tekerlek: bir kademe büyüt (1) veya küçült (-1).
    zoom_requested = Signal(int)

    def __init__(
        self,
        model: PageModel,
        *,
        channel: str,
        cell: QSize,
        thumbnail: QSize,
        is_grid: bool,
    ) -> None:
        super().__init__()

        self._channel = channel
        self._cell = cell
        self.thumbnail = thumbnail
        self.is_grid = is_grid
        self._images: PageImages | None = None
        self._sources: PageRequests | None = None
        self._drop_row: int | None = None
        # Belgede bulunulan sayfa; seçimden ayrıdır.
        self.current_page: PageId | None = None

        self.setObjectName("editorPageGrid" if is_grid else "editorPageStrip")
        self.setProperty(DRAWS_OWN_FOCUS, True)
        self.setModel(model)
        self.setItemDelegate(_PageDelegate(self))
        self.setFrameShape(self.Shape.NoFrame)
        self.setUniformItemSizes(True)
        self.setSelectionMode(self.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.setResizeMode(self.ResizeMode.Adjust)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda point: self.menu_requested.emit(
                self.viewport().mapToGlobal(point)
            )
        )

        if is_grid:
            self.setFlow(self.Flow.LeftToRight)
            self.setWrapping(True)

        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

        self.verticalScrollBar().valueChanged.connect(self.request_images)
        self.doubleClicked.connect(
            lambda index: self.page_opened.emit(index.row())
        )

    def attach(self, images: PageImages, sources: PageRequests) -> None:
        self._images, self._sources = images, sources
        images.image_ready.connect(self._update_view)
        sources.ready.connect(self.request_images)

    def cell_size(self) -> QSize:
        """Yazı büyüyünce altındaki satır da büyür."""
        extra = scaled_text(_CAPTION_GAP) - _CAPTION_GAP

        return QSize(self._cell.width(), self._cell.height() + extra)

    def set_sizes(self, cell: QSize, thumbnail: QSize) -> None:
        """Görünümün başındaki sayfa yerinde kalır."""
        rows = self._visible_rows()
        self._cell, self.thumbnail = cell, thumbnail
        self.scheduleDelayedItemsLayout()
        self.executeDelayedItemsLayout()
        self._center_grid()

        if rows:
            self.scrollTo(
                self.model().index(rows[0]), self.ScrollHint.PositionAtTop
            )

        self.request_images()

    def refresh(self) -> None:
        self.scheduleDelayedItemsLayout()
        self._update_view()

    def show_current(self, page_id: PageId) -> None:
        self.current_page = page_id
        self._update_view()

    def selected_rows(self) -> list[int]:
        return sorted(
            index.row() for index in self.selectionModel().selectedIndexes()
        )

    def select_rows(self, rows: Iterable[int]) -> None:
        """Klavye imleci ilk satıra gelir."""
        rows = sorted(rows)
        model = self.model()
        chosen = QItemSelection()

        for row in rows:
            chosen.select(model.index(row), model.index(row))

        flags = QItemSelectionModel.SelectionFlag
        self.selectionModel().select(chosen, flags.ClearAndSelect)

        if rows:
            self.selectionModel().setCurrentIndex(
                model.index(rows[0]), flags.NoUpdate
            )

    def picture(self, page: SessionPage) -> object | None:
        source = page.source or self._sources.find(page)

        return source and self._images.find(source, self.pixels(page))

    def pixels(self, page: SessionPage) -> QSize:
        size = self.fitted(page)
        ratio = self.devicePixelRatioF()

        return QSize(
            round(size.width() * ratio), round(size.height() * ratio)
        )

    def fitted(self, page: SessionPage) -> QSize:
        width, height = page.geometry.display_size
        scale = min(
            self.thumbnail.width() / width, self.thumbnail.height() / height
        )

        return QSize(
            max(1, round(width * scale)), max(1, round(height * scale))
        )

    def request_images(self) -> None:
        """Yalnızca görünen sayfaların küçük resmi çizilir."""
        state = self.model().state

        if self._images is None or state is None:
            return

        pages = (
            [state.page_at(row) for row in self._visible_rows()]
            if self.isVisible()
            else []
        )
        self._sources.want(
            self._channel, [page for page in pages if page.source is None]
        )
        self._images.want(
            self._channel,
            [
                (source, self.pixels(page))
                for page in pages
                if (source := page.source or self._sources.find(page))
            ],
        )
        self._update_view()

    def _visible_rows(self) -> range:
        count = self.model().rowCount()
        height = self.cell_size().height()
        columns = self._columns()
        top = self.verticalScrollBar().value()
        first = top // height * columns
        last = ((top + self.viewport().height()) // height + 1) * columns

        return range(min(first, count), min(last, count))

    def _columns(self) -> int:
        if not self.is_grid:
            return 1

        return max(1, self.viewport().width() // self._cell.width())

    def _update_view(self, *_: object) -> None:
        self.viewport().update()

    # ------------------------------------------------------------------
    # Olaylar

    def resizeEvent(self, event: object) -> None:
        self._center_grid()
        super().resizeEvent(event)
        self.request_images()

    def _center_grid(self) -> None:
        if self.is_grid:
            # Kaydırma çubuğunun yeri hep ayrıdır.
            room = self.width() - self.verticalScrollBar().sizeHint().width()
            used = max(1, room // self._cell.width()) * self._cell.width()
            margin = max(0, (room - used) // 2)
            self.setViewportMargins(margin, 0, 0, 0)

    def wheelEvent(self, event: object) -> None:
        step = event.angleDelta().y()

        if (
            self.is_grid
            and step
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            self.zoom_requested.emit(1 if step > 0 else -1)
            event.accept()
        else:
            super().wheelEvent(event)

    def showEvent(self, event: object) -> None:
        super().showEvent(event)
        self.request_images()

    def hideEvent(self, event: object) -> None:
        super().hideEvent(event)
        self.request_images()

    def keyPressEvent(self, event: object) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_requested.emit()
        elif (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and self.currentIndex().isValid()
        ):
            self.page_opened.emit(self.currentIndex().row())
        elif event.key() == Qt.Key.Key_Escape:
            # Izgaradan çıkış çalışma alanınındır.
            event.ignore()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event: object) -> None:
        # Sağ tık, seçili sayfaların seçimini bozmaz.
        index = self.indexAt(event.position().toPoint())

        if (
            event.button() == Qt.MouseButton.RightButton
            and self.selectionModel().isSelected(index)
        ):
            return

        super().mousePressEvent(event)

    def dragEnterEvent(self, event: object) -> None:
        if event.source() is self:
            event.acceptProposedAction()
        else:
            # Dışarıdan bırakılan PDF'i sayfa karşılar.
            event.ignore()

    def dragMoveEvent(self, event: object) -> None:
        # Kenara yaklaşınca kaydırmayı temel sınıf yapar.
        super().dragMoveEvent(event)
        event.acceptProposedAction()
        self._show_drop(self._row_at(event.position()))

    def dragLeaveEvent(self, event: object) -> None:
        super().dragLeaveEvent(event)
        self._show_drop(None)

    def dropEvent(self, event: object) -> None:
        row = self._row_at(event.position())
        event.acceptProposedAction()
        self.stopAutoScroll()
        self.setState(QAbstractItemView.State.NoState)
        self._show_drop(None)
        self.pages_dropped.emit(row)

    def startDrag(self, actions: Qt.DropAction) -> None:
        super().startDrag(actions)
        self._show_drop(None)

    def _show_drop(self, row: int | None) -> None:
        self._drop_row = row
        self._update_view()

    def _row_at(self, point: QPointF) -> int:
        """Bırakılan yerin önündeki sınır; son sayfadan sonrası da olur."""
        index = self.indexAt(point.toPoint())

        if not index.isValid():
            return self.model().rowCount()

        center = self.visualRect(index).center()
        is_after = (
            point.x() > center.x()
            if self.is_grid
            else point.y() > center.y()
        )

        return index.row() + is_after

    def paintEvent(self, event: object) -> None:
        super().paintEvent(event)

        if self._drop_row is None:
            return

        count = self.model().rowCount()
        is_last = self._drop_row >= count
        cell = self.visualRect(
            self.model().index(min(self._drop_row, count - 1))
        )

        if self.is_grid:
            x = cell.right() if is_last else cell.left()
            bar = QRectF(
                x - _BAR_WIDTH / 2, cell.top() + 6, _BAR_WIDTH,
                cell.height() - 34,
            )
        else:
            y = cell.bottom() if is_last else cell.top()
            bar = QRectF(
                16, max(0, y - 2), self.viewport().width() - 32, _BAR_WIDTH
            )

        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tones().selection))
        painter.drawRoundedRect(bar, _BAR_WIDTH / 2, _BAR_WIDTH / 2)


class _PageDelegate(QStyledItemDelegate):
    def __init__(self, view: PageList) -> None:
        super().__init__(view)

        self._view = view

    def sizeHint(
        self, _option: QStyleOptionViewItem, _index: QModelIndex
    ) -> QSize:
        size = self._view.cell_size()

        # Şeridin hücresi, kaydırma çubuğu varken de taşmaz.
        return size if self._view.is_grid else QSize(1, size.height())

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        view, shades = self._view, tones()
        page = index.model().page_at(index)
        cell = QRect(option.rect)
        flags = QStyle.StateFlag
        is_picked = bool(option.state & flags.State_Selected)
        is_current = page.id == view.current_page

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        if is_picked or option.state & flags.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(
                QColor(shades.active if is_picked else shades.hover)
            )
            painter.drawRoundedRect(
                cell.adjusted(7, 1, -7, -3), _RADIUS, _RADIUS
            )

        if (
            option.state & flags.State_HasFocus
            and view.window().testAttribute(
                Qt.WidgetAttribute.WA_KeyboardFocusChange
            )
        ):
            painter.setPen(QPen(QColor(shades.selection), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(
                cell.adjusted(7, 1, -7, -3), _RADIUS, _RADIUS
            )

        self._paint_thumbnail(painter, cell, page, is_picked, is_current)
        self._paint_caption(
            painter, cell, page, index.row(), is_picked or is_current
        )
        painter.restore()

    def _paint_thumbnail(
        self,
        painter: QPainter,
        cell: QRect,
        page: SessionPage,
        is_picked: bool,
        is_current: bool,
    ) -> None:
        shades = tones()
        size = self._view.fitted(page)
        area = QRectF(
            cell.center().x() - size.width() / 2,
            cell.y()
            + _PADDING
            + (self._view.thumbnail.height() - size.height()) / 2,
            size.width(),
            size.height(),
        )
        painter.fillRect(area, PAPER)

        if (image := self._view.picture(page)) is not None:
            painter.drawImage(area, image)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(
                QColor(
                    shades.selection
                    if is_current or is_picked
                    else shades.line
                ),
                2 if is_current else 1,
            )
        )
        painter.drawRect(area.adjusted(-1, -1, 1, 1))

        if is_picked and self._view.is_grid:
            _paint_mark(painter, area.topRight())

    def _paint_caption(
        self,
        painter: QPainter,
        cell: QRect,
        page: SessionPage,
        row: int,
        is_strong: bool,
    ) -> None:
        shades = tones()
        number_font = QFont(self._view.font())
        number_font.setPixelSize(scaled_text(13))
        number_font.setWeight(
            QFont.Weight.DemiBold if is_strong else QFont.Weight.Medium
        )
        note_font = QFont(number_font)
        note_font.setPixelSize(scaled_text(12))
        note_font.setWeight(QFont.Weight.Medium)

        number, note = str(row + 1), note_text(page, row)
        number_width = QFontMetricsF(number_font).horizontalAdvance(number)
        note_metrics = QFontMetricsF(note_font)
        room = cell.width() - 2 * _PADDING - number_width - _NOTE_GAP
        note = note_metrics.elidedText(
            note, Qt.TextElideMode.ElideRight, room
        )
        note_width = note_metrics.horizontalAdvance(note)
        total = number_width + (_NOTE_GAP + note_width if note else 0)
        x = cell.center().x() - total / 2
        y = (
            cell.y()
            + _PADDING
            + self._view.thumbnail.height()
            + scaled_text(_CAPTION_GAP)
        )

        painter.setFont(number_font)
        painter.setPen(
            QColor(shades.active_text if is_strong else shades.text)
        )
        painter.drawText(QPointF(x, y), number)

        if note:
            painter.setFont(note_font)
            painter.setPen(QColor(shades.muted))
            painter.drawText(QPointF(x + number_width + _NOTE_GAP, y), note)


def _paint_mark(painter: QPainter, corner: QPointF) -> None:
    """Seçili sayfanın köşesindeki onay işareti; renge bağlı kalmaz."""
    shades = tones()
    center = corner + QPointF(-_MARK_RADIUS - 5, _MARK_RADIUS + 5)
    painter.setPen(QPen(PAPER, 1.5))
    painter.setBrush(QColor(shades.selection))
    painter.drawEllipse(center, _MARK_RADIUS, _MARK_RADIUS)
    pen = QPen(PAPER, 2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawPolyline(
        [center + QPointF(x, y) for x, y in ((-4, 0), (-1, 3), (4, -3))]
    )
