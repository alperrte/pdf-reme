from PySide6.QtCore import QEvent, QMimeData, QPoint, QRect, QSize, QSizeF, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QImage, QPainter, QPixmap
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.presentation.widgets.page_image_loader import PageImageLoader

PAGE_MIME = "application/x-pdfreme-page"

THUMB_WIDTH = 150
THUMB_HEIGHT = 224
IMAGE_BOX_WIDTH = 128
IMAGE_BOX_HEIGHT = 158
_GRID_SPACING = 14
_GRID_MARGIN = 6
_THUMB_RENDER_SCALE = 1.5
_MAX_CACHED_IMAGES = 200
_SCROLL_MARGIN = 24


def _thumbnail_size(point_size: QSizeF) -> QSize | None:
    """Sayfanın küçük resim kutusuna sığan çizim boyutu."""
    if point_size.width() <= 0 or point_size.height() <= 0:
        return None

    scale = min(
        IMAGE_BOX_WIDTH / point_size.width(),
        IMAGE_BOX_HEIGHT / point_size.height(),
    )

    return QSize(
        max(1, int(point_size.width() * scale * _THUMB_RENDER_SCALE)),
        max(1, int(point_size.height() * scale * _THUMB_RENDER_SCALE)),
    )


def _thumbnail_pixmap(rendered: QImage) -> QPixmap:
    if rendered.isNull():
        return QPixmap()

    # Sayfa şeffaf çizilir; koyu temada okunaklı kalması için beyaza oturtulur.
    image = QImage(rendered.size(), QImage.Format.Format_RGB32)
    image.fill(QColor("white"))

    painter = QPainter(image)
    painter.drawImage(0, 0, rendered)
    painter.end()

    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(_THUMB_RENDER_SCALE)

    return pixmap


class PageThumbnail(QFrame):
    """Tek sayfanın küçük resmi; tıklayınca seçilir, sürüklenince taşınır."""

    clicked = Signal(int)

    def __init__(
        self,
        parent: QWidget | None = None,
        draggable: bool = True,
    ) -> None:
        super().__init__(parent)

        self.page_number = 0
        self._draggable = draggable
        self._press_position: QPoint | None = None

        self.setObjectName("editThumb")
        self.setProperty("selected", False)
        self.setProperty("current", False)
        self.setFixedSize(THUMB_WIDTH, THUMB_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(6)

        self._image_label = QLabel()
        self._image_label.setObjectName("editThumbImage")
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label.setFixedSize(IMAGE_BOX_WIDTH, IMAGE_BOX_HEIGHT)

        self._number_label = QLabel()
        self._number_label.setObjectName("editThumbNumber")
        self._number_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._identity_label = QLabel()
        self._identity_label.setObjectName("editThumbIdentity")
        self._identity_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._identity_label.setVisible(False)

        layout.addWidget(self._image_label, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self._number_label)
        layout.addWidget(self._identity_label)

    def set_page_number(self, page_number: int) -> None:
        self.page_number = page_number
        self._number_label.setText(str(page_number))

    def set_pixmap(self, pixmap: QPixmap) -> None:
        self._image_label.setPixmap(pixmap)

    def set_identity_text(self, text: str) -> None:
        """Orijinal sayfa kimliği ikinci satırı; boşsa gizlenir (gürültü yok)."""
        self._identity_label.setText(text)
        self._identity_label.setVisible(bool(text))

    def set_selected(self, selected: bool) -> None:
        self._set_flag("selected", selected)

    def set_current(self, current: bool) -> None:
        """Klavyeyle gezilen sayfa."""
        self._set_flag("current", current)

    def _set_flag(self, name: str, value: bool) -> None:
        if bool(self.property(name)) == value:
            return

        self.setProperty(name, value)

        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_position = event.position().toPoint()

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (
            not self._draggable
            or self._press_position is None
            or not event.buttons() & Qt.MouseButton.LeftButton
        ):
            return

        distance = (
            event.position().toPoint() - self._press_position
        ).manhattanLength()

        if distance < QApplication.startDragDistance():
            return

        self._press_position = None

        mime = QMimeData()
        mime.setData(PAGE_MIME, str(self.page_number).encode("ascii"))

        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.grab().scaledToWidth(90))
        drag.setHotSpot(QPoint(45, 20))
        drag.exec(Qt.DropAction.MoveAction)

    def mouseReleaseEvent(self, event) -> None:
        if (
            self._press_position is not None
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._press_position = None
            self.clicked.emit(self.page_number)

        super().mouseReleaseEvent(event)


class PageThumbnailView(QScrollArea):
    """Sayfa küçük resimlerini satırlara dizen, kaydırılabilir görünüm.

    Binlerce sayfada da akıcı kalmak için yalnızca görünen bölgenin yakınındaki
    küçük resimlerin bileşeni kurulur ve kaydırdıkça yeniden kullanılır.
    Oklarla gezilir, Boşluk ya da Enter tıklamanın yerine geçer.
    """

    page_clicked = Signal(int)
    page_dropped = Signal(int, int, bool)  # taşınan, hedef, hedefin sonrasına mı

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        single_column: bool = False,
        draggable: bool = False,
    ) -> None:
        super().__init__(parent)

        self._single_column = single_column
        self._draggable = draggable

        self._document: QPdfDocument | None = None
        # Baştan okunur: sayfa çizilirken sormak çizimin bitmesini bekletir.
        self._point_sizes: list[QSizeF] = []
        self._columns = 1
        self._current: int | None = None
        self._selected: set[int] = set()
        self._identities: list[str] = []

        # Görünen bölgedeki küçük resimler (0 tabanlı sıra) ve yedekleri
        self._thumbs: dict[int, PageThumbnail] = {}
        self._spare_thumbs: list[PageThumbnail] = []
        self._images: dict[int, QPixmap] = {}

        self._loader = PageImageLoader(self)
        self._loader.image_ready.connect(self._on_image_ready)

        self.setObjectName("dashboardScrollArea")
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        self._content = QWidget()
        self._content.setObjectName("dashboardContent")
        self._content.setAcceptDrops(draggable)
        self._content.installEventFilter(self)
        self.setWidget(self._content)

        self.verticalScrollBar().valueChanged.connect(self._sync_thumbs)

    # ------------------------------------------------------------------
    # Genel arayüz
    # ------------------------------------------------------------------

    @property
    def page_count(self) -> int:
        return len(self._point_sizes)

    def set_document(
        self, document: QPdfDocument | None, *, keep_scroll: bool = False
    ) -> None:
        scroll = self.verticalScrollBar().value() if keep_scroll else 0

        self._loader.set_document(document)
        self._document = document
        self._point_sizes = [
            document.pagePointSize(index)
            for index in range(document.pageCount() if document else 0)
        ]
        self._images.clear()
        self._reset_current(keep=keep_scroll)

        for index in list(self._thumbs):
            self._release_thumb(index)

        self._relayout()
        self.verticalScrollBar().setValue(scroll)

    def detach_document(self) -> None:
        """Görünümü ve konumu koruyarak belgeyi bırakır; belge bundan sonra
        kapatılıp yeniden yüklenebilir. Ardından `set_document` çağrılmalıdır."""
        self._loader.set_document(None)
        self._document = None

    def set_selection(self, selected: set[int]) -> None:
        self._selected = set(selected)

        for thumb in self._thumbs.values():
            thumb.set_selected(thumb.page_number in self._selected)

    def set_identities(self, labels: list[str]) -> None:
        """`labels[i]`: (i+1). sayfanın ikinci satır metni (boş = gösterme)."""
        self._identities = list(labels)

        for index, thumb in self._thumbs.items():
            thumb.set_identity_text(self._identity(index))

    def ensure_visible(self, page_number: int) -> None:
        if not 1 <= page_number <= self.page_count:
            return

        rect = self._thumb_rect(page_number - 1)
        bar = self.verticalScrollBar()

        if rect.top() - _SCROLL_MARGIN < bar.value():
            bar.setValue(rect.top() - _SCROLL_MARGIN)
        elif rect.bottom() + _SCROLL_MARGIN > (
            bar.value() + self.viewport().height()
        ):
            bar.setValue(
                rect.bottom() + _SCROLL_MARGIN - self.viewport().height()
            )

    # ------------------------------------------------------------------
    # Yerleşim
    # ------------------------------------------------------------------

    def _thumb_rect(self, index: int) -> QRect:
        row, column = divmod(index, self._columns)

        return QRect(
            _GRID_MARGIN + column * (THUMB_WIDTH + _GRID_SPACING),
            _GRID_MARGIN + row * (THUMB_HEIGHT + _GRID_SPACING),
            THUMB_WIDTH,
            THUMB_HEIGHT,
        )

    def _relayout(self) -> None:
        viewport = self.viewport().size()
        available = viewport.width() - 2 * _GRID_MARGIN

        self._columns = (
            1
            if self._single_column
            else max(
                1,
                (available + _GRID_SPACING) // (THUMB_WIDTH + _GRID_SPACING),
            )
        )

        height = (
            self._thumb_rect(self.page_count - 1).bottom() + 1 + _GRID_MARGIN
            if self.page_count
            else 0
        )

        self._content.resize(viewport.width(), max(height, viewport.height()))

        # Pencere henüz gösterilmediyse Qt aralığı sonra hesaplar; konum
        # hemen ayarlanabilsin.
        self.verticalScrollBar().setRange(
            0, max(0, self._content.height() - viewport.height())
        )

        for index, thumb in self._thumbs.items():
            thumb.move(self._thumb_rect(index).topLeft())

        self._sync_thumbs()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)

        self._relayout()

    # ------------------------------------------------------------------
    # Görünen küçük resimler
    # ------------------------------------------------------------------

    def _near_indexes(self) -> range:
        """Görünen satırlarla birer ekran öncesi ve sonrası."""
        if not self.page_count:
            return range(0)

        top = self.verticalScrollBar().value()
        height = self.viewport().height()
        row_height = THUMB_HEIGHT + _GRID_SPACING

        first_row = max(0, top - height) // row_height
        last_row = (top + 2 * height) // row_height

        return range(
            min(self.page_count, first_row * self._columns),
            min(self.page_count, (last_row + 1) * self._columns),
        )

    def _sync_thumbs(self) -> None:
        near = self._near_indexes()

        for index in [index for index in self._thumbs if index not in near]:
            self._release_thumb(index)

        for index in near:
            if index not in self._thumbs:
                self._place_thumb(index)

        self._request_images(near)

    def _place_thumb(self, index: int) -> None:
        if self._spare_thumbs:
            thumb = self._spare_thumbs.pop()
        else:
            thumb = PageThumbnail(self._content, self._draggable)
            thumb.clicked.connect(self._on_thumb_clicked)

        thumb.set_page_number(index + 1)
        thumb.set_identity_text(self._identity(index))
        thumb.set_selected(index + 1 in self._selected)
        thumb.set_current(index + 1 == self._current and self.hasFocus())
        thumb.set_pixmap(self._images.get(index, QPixmap()))
        thumb.move(self._thumb_rect(index).topLeft())
        thumb.show()

        self._thumbs[index] = thumb

    def _release_thumb(self, index: int) -> None:
        # Silinmez: o sırada sürüklenen küçük resim de olabilir.
        thumb = self._thumbs.pop(index)
        thumb.hide()
        self._spare_thumbs.append(thumb)

    def _identity(self, index: int) -> str:
        return self._identities[index] if index < len(self._identities) else ""

    def _request_images(self, near: range) -> None:
        if self._document is None:
            return

        top = self.verticalScrollBar().value() + self.viewport().height() // 2
        missing = sorted(
            (index for index in near if index not in self._images),
            key=lambda index: abs(self._thumb_rect(index).center().y() - top),
        )
        requests = []

        for index in missing:
            size = _thumbnail_size(self._point_sizes[index])

            if size is not None:
                requests.append((index, size))

        self._loader.want(requests)

    def _on_image_ready(self, index: int, image: QImage) -> None:
        self._images[index] = _thumbnail_pixmap(image)

        if index in self._thumbs:
            self._thumbs[index].set_pixmap(self._images[index])

        if len(self._images) > _MAX_CACHED_IMAGES:
            del self._images[
                max(self._images, key=lambda other: abs(other - index))
            ]

    # ------------------------------------------------------------------
    # Fare ve klavye
    # ------------------------------------------------------------------

    def _on_thumb_clicked(self, page_number: int) -> None:
        self._current = page_number
        self._show_current()
        self.page_clicked.emit(page_number)

    def _reset_current(self, *, keep: bool) -> None:
        if keep and self._current is not None and self.page_count:
            self._current = min(self._current, self.page_count)
        else:
            self._current = 1 if self.page_count and self.hasFocus() else None

    def _show_current(self) -> None:
        for thumb in self._thumbs.values():
            thumb.set_current(
                self.hasFocus() and thumb.page_number == self._current
            )

    def _move_current(self, page_number: int) -> None:
        self._current = min(max(1, page_number), self.page_count)
        self.ensure_visible(self._current)
        self._show_current()
        self.setAccessibleDescription(str(self._current))

    def keyPressEvent(self, event) -> None:
        key = event.key()

        if not self.page_count:
            super().keyPressEvent(event)
            return

        current = self._current or 0
        targets = {
            Qt.Key.Key_Left: current - 1,
            Qt.Key.Key_Right: current + 1,
            Qt.Key.Key_Up: current - self._columns,
            Qt.Key.Key_Down: current + self._columns if current else 1,
            Qt.Key.Key_Home: 1,
            Qt.Key.Key_End: self.page_count,
        }

        if key in targets:
            self._move_current(targets[key])
        elif current and key in (
            Qt.Key.Key_Space,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
        ):
            self.page_clicked.emit(current)
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)

        self._reset_current(keep=True)
        self._show_current()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)

        self._show_current()

    # ------------------------------------------------------------------
    # Sürükle-bırak (sayfa sıralama)
    # ------------------------------------------------------------------

    def eventFilter(self, watched, event) -> bool:
        if watched is self._content and self._draggable:
            if event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
                if event.mimeData().hasFormat(PAGE_MIME):
                    event.acceptProposedAction()
                else:
                    event.ignore()
                return True

            if event.type() == QEvent.Type.Drop:
                self._drop_page(event)
                return True

        return super().eventFilter(watched, event)

    def _drop_page(self, event) -> None:
        mime = event.mimeData()

        if not mime.hasFormat(PAGE_MIME) or not self._thumbs:
            event.ignore()
            return

        moved_page = int(bytes(mime.data(PAGE_MIME)).decode("ascii"))
        position = event.position().toPoint()

        target = min(
            self._thumbs.values(),
            key=lambda thumb: (
                (thumb.geometry().center() - position).manhattanLength()
            ),
        )

        if self._single_column:
            after = position.y() > target.geometry().center().y()
        else:
            after = position.x() > target.geometry().center().x()

        event.acceptProposedAction()

        self.page_dropped.emit(moved_page, target.page_number, after)
