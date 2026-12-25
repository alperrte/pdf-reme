from bisect import bisect_right
from collections.abc import Callable

import shiboken6
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import (
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.presentation.widgets.page_image_loader import PageImageLoader

_MARGIN = 22
_SPACING = 20
_LABEL_HEIGHT = 22
_LABEL_GAP = 4
_IDENTITY_HEIGHT = 16
# Sayfa görüntüsünün altındaki iki yazı satırı
_CAPTION_HEIGHT = _LABEL_GAP + _LABEL_HEIGHT + _LABEL_GAP + _IDENTITY_HEIGHT

_MIN_ZOOM = 0.4
_MAX_ZOOM = 3.0
_ZOOM_STEP = 1.25

_MAX_FIT_WIDTH = 900
_MAX_RENDER_WIDTH = 2400
_MAX_CACHED_PAGES = 10
_FLASH_MS = 900
_DEFAULT_PAGE_SIZE = (595.0, 842.0)


class PageSlot(QWidget):
    """Kaydırmalı görünümde tek sayfa: beyaz çerçeve + altında sayfa numarası."""

    clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.page_number = 0

        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(_LABEL_GAP)

        self._frame = QLabel()
        self._frame.setObjectName("pageViewFrame")
        self._frame.setProperty("selected", False)
        self._frame.setProperty("flash", False)
        self._frame.setScaledContents(True)

        self._number = QLabel()
        self._number.setObjectName("pageViewNumber")
        self._number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._number.setFixedHeight(_LABEL_HEIGHT)

        self._identity = QLabel()
        self._identity.setObjectName("pageViewIdentity")
        self._identity.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._identity.setFixedHeight(_IDENTITY_HEIGHT)

        layout.addWidget(self._frame)
        layout.addWidget(self._number)
        layout.addWidget(self._identity)

    def set_page_number(self, page_number: int) -> None:
        self.page_number = page_number
        self._number.setText(str(page_number))

    def set_identity_text(self, text: str) -> None:
        """Orijinal sayfa kimliği ikinci satırı; boşsa görünmez metin kalır
        (gürültü yok), ama yükseklik hesaplarını basit tutmak için satır
        yeri her sayfada aynı sabit boyutta ayrılır."""
        self._identity.setText(text)

    def set_page_size(self, width: int, height: int) -> None:
        self._frame.setFixedSize(width, height)
        self.setFixedSize(width, height + _CAPTION_HEIGHT)

    def set_pixmap(self, pixmap: QPixmap) -> None:
        self._frame.setPixmap(pixmap)

    def set_selected(self, selected: bool) -> None:
        self._set_frame_flag("selected", selected)

    def set_flash(self, flash: bool) -> None:
        self._set_frame_flag("flash", flash)

    def _set_frame_flag(self, name: str, value: bool) -> None:
        if bool(self._frame.property(name)) == value:
            return

        self._frame.setProperty(name, value)

        self._frame.style().unpolish(self._frame)
        self._frame.style().polish(self._frame)

    def mouseReleaseEvent(self, event) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            self.clicked.emit(self.page_number)

        super().mouseReleaseEvent(event)


class PageScrollView(QScrollArea):
    """PDF sayfalarını Acrobat gibi alt alta gösteren kaydırmalı görünüm.

    Yalnızca görünür alana yakın sayfaların bileşeni kurulur ve kaydırdıkça
    yeniden kullanılır; sayfa çizilene kadar beyaz çerçeve görünür.
    Zoom 1.0, "genişliğe sığdır" anlamına gelir.
    """

    page_clicked = Signal(int)
    current_page_changed = Signal(int)
    zoom_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.setObjectName("pageScrollArea")
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setWidgetResizable(False)
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn
        )
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        self._content = QWidget()
        self._content.setObjectName("pageScrollContent")
        self.setWidget(self._content)

        self._document: QPdfDocument | None = None
        # Görünür alana yakın sayfalar (0 tabanlı sıra) ve yedekleri
        self._slots: dict[int, PageSlot] = {}
        self._spare_slots: list[PageSlot] = []
        self._point_sizes: list[tuple[float, float]] = []
        self._sizes: list[QSize] = []
        self._offsets: list[int] = []
        # Çizilmiş sayfalar: istenen genişlik ve görüntü
        self._images: dict[int, tuple[int, QPixmap]] = {}
        self._selected: set[int] = set()
        self._flashing: set[int] = set()
        self._identities: list[str] = []
        self._zoom = 1.0
        self._current = 0
        # `_apply_scroll`'un gecikmeli (`singleShot`) tekrarlarının, aradan
        # yeni bir `set_document`/`scroll_to` çağrısı geçtikten SONRA ateşleyip
        # eski hedefe geri sarmasını önlemek için kendi kendine yeten bir jeton.
        self._scroll_generation = 0

        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(0)
        self._render_timer.timeout.connect(self._request_images)

        self._loader = PageImageLoader(self)
        self._loader.image_ready.connect(self._on_image_ready)

        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.setInterval(_FLASH_MS)
        self._flash_timer.timeout.connect(self._clear_flash)

        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(60)
        self._resize_timer.timeout.connect(self._on_resized)

        self.verticalScrollBar().valueChanged.connect(self._on_scrolled)

    # ------------------------------------------------------------------
    # Genel arayüz
    # ------------------------------------------------------------------

    @property
    def zoom(self) -> float:
        return self._zoom

    @property
    def current_page(self) -> int:
        return self._current + 1 if self._point_sizes else 0

    @property
    def page_count(self) -> int:
        return len(self._point_sizes)

    def set_document(
        self,
        document: QPdfDocument | None,
        *,
        keep_scroll: bool = False,
        anchor: tuple[int, float] | None = None,
    ) -> None:
        """`anchor` = (sayfa no, sayfa içi oran); verilirse konum piksel
        yerine sayfa kimliğiyle (`scroll_position` çıktısı) geri yüklenir."""
        previous_scroll = self.verticalScrollBar().value()

        # Önceki durumdan kalmış gecikmeli `_apply_scroll` tekrarları artık
        # geçersiz; bu belge/durum için yeni bir nesil başlatılır.
        self._scroll_generation += 1

        self._loader.set_document(document)
        self._document = document
        self._images.clear()
        self._flashing.clear()
        self._point_sizes = []

        for index in list(self._slots):
            self._release_slot(index)

        count = document.pageCount() if document is not None else 0

        for index in range(count):
            size = document.pagePointSize(index)

            if size.width() <= 0 or size.height() <= 0:
                self._point_sizes.append(_DEFAULT_PAGE_SIZE)
            else:
                self._point_sizes.append((size.width(), size.height()))

        self._current = min(self._current, max(0, count - 1))

        self._relayout()

        if anchor is not None:
            self._restore_anchor((max(0, anchor[0] - 1), anchor[1]))
        else:
            self.verticalScrollBar().setValue(
                previous_scroll if keep_scroll else 0
            )

            if not keep_scroll:
                self._current = 0

        self._update_current()
        self._schedule_render()

    def detach_document(self) -> None:
        """Görünümü ve konumu koruyarak belgeyi bırakır; belge bundan sonra
        kapatılıp yeniden yüklenebilir. Ardından `set_document` çağrılmalıdır."""
        self._loader.set_document(None)
        self._document = None

    def scroll_position(self) -> tuple[int, float]:
        """Görünümün üst kenarındaki sayfa (1 tabanlı) + sayfa içi oran."""
        index, fraction = self._anchor()

        return index + 1, fraction

    def clear(self) -> None:
        self.set_document(None)

    def set_selection(self, selected: set[int]) -> None:
        self._selected = set(selected)

        for slot in self._slots.values():
            slot.set_selected(slot.page_number in self._selected)

    def set_identities(self, labels: list[str]) -> None:
        """`labels[i]`: (i+1). sayfanın ikinci satır metni (boş = gösterme)."""
        self._identities = list(labels)

        for index, slot in self._slots.items():
            slot.set_identity_text(self._identity(index))

    def scroll_to(self, page: int, *, only_if_hidden: bool = False) -> None:
        index = page - 1

        if not 0 <= index < len(self._sizes):
            return

        top = self._offsets[index]
        height = self._slot_height(index)

        value = self.verticalScrollBar().value()
        viewport_height = self.viewport().height()

        if only_if_hidden and (
            top >= value and top + height <= value + viewport_height
        ):
            return

        self._scroll_generation += 1
        self._apply_scroll(
            max(0, top - _MARGIN // 2), tries=3, generation=self._scroll_generation
        )

    def flash(self, pages) -> None:
        self._flashing = set(pages)
        self._show_flash()
        self._flash_timer.start()

    def _clear_flash(self) -> None:
        self._flashing.clear()
        self._show_flash()

    def _show_flash(self) -> None:
        for slot in self._slots.values():
            slot.set_flash(slot.page_number in self._flashing)

    def zoom_in(self) -> None:
        self.set_zoom(self._zoom * _ZOOM_STEP)

    def zoom_out(self) -> None:
        self.set_zoom(self._zoom / _ZOOM_STEP)

    def zoom_fit(self) -> None:
        self.set_zoom(1.0)

    def set_zoom(self, zoom: float) -> None:
        zoom = min(_MAX_ZOOM, max(_MIN_ZOOM, zoom))

        if abs(zoom - self._zoom) < 1e-6:
            return

        self._zoom = zoom
        self._relayout_keeping_position()

        self.zoom_changed.emit(self._zoom)

    # ------------------------------------------------------------------
    # Yerleşim
    # ------------------------------------------------------------------

    def _identity(self, index: int) -> str:
        return self._identities[index] if index < len(self._identities) else ""

    def _slot_height(self, index: int) -> int:
        return self._sizes[index].height() + _CAPTION_HEIGHT

    def _fit_width(self) -> int:
        available = self.viewport().width() - 2 * _MARGIN

        return max(160, min(available, _MAX_FIT_WIDTH))

    def _relayout(self) -> None:
        viewport = self.viewport().size()

        self._sizes = []
        self._offsets = []

        if not self._point_sizes:
            self._content.resize(viewport)
            return

        max_point_width = max(width for width, _ in self._point_sizes) or 1.0
        fit = self._fit_width() * self._zoom

        y = _MARGIN
        widest = 0

        for index, (point_width, point_height) in enumerate(
            self._point_sizes
        ):
            width = max(48, round(fit * point_width / max_point_width))
            height = max(48, round(width * point_height / point_width))

            self._sizes.append(QSize(width, height))
            self._offsets.append(y)
            widest = max(widest, width)

            y += self._slot_height(index) + _SPACING

        content_width = max(viewport.width(), widest + 2 * _MARGIN)
        content_height = max(y - _SPACING + _MARGIN, viewport.height())

        self._content.resize(content_width, content_height)

        for index, slot in self._slots.items():
            self._place_slot(index, slot)

        self._sync_slots()

    def _place_slot(self, index: int, slot: PageSlot) -> None:
        size = self._sizes[index]

        slot.set_page_size(size.width(), size.height())
        slot.move(
            (self._content.width() - size.width()) // 2, self._offsets[index]
        )

    def _anchor(self) -> tuple[int, float]:
        if not self._sizes:
            return 0, 0.0

        value = self.verticalScrollBar().value()
        index = max(
            0, bisect_right(self._offsets, value + _SPACING // 2) - 1
        )

        height = self._slot_height(index)

        return index, (value - self._offsets[index]) / height

    def _restore_anchor(self, anchor: tuple[int, float]) -> None:
        index, fraction = anchor

        if not self._sizes:
            return

        index = min(index, len(self._sizes) - 1)

        self.verticalScrollBar().setValue(
            round(
                self._offsets[index]
                + fraction * self._slot_height(index)
            )
        )

    def _relayout_keeping_position(self) -> None:
        anchor = self._anchor()

        self._relayout()
        self._restore_anchor(anchor)

        self._update_current()
        self._schedule_render()

    def _apply_scroll(self, target: int, tries: int, generation: int) -> None:
        if generation != self._scroll_generation:
            return

        bar = self.verticalScrollBar()
        bar.setValue(target)

        if bar.value() != target and tries > 0:
            QTimer.singleShot(
                30,
                lambda: shiboken6.isValid(self)
                and self._apply_scroll(target, tries - 1, generation),
            )

    def _on_resized(self) -> None:
        if self._sizes:
            self._relayout_keeping_position()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)

        self._resize_timer.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)

        self._resize_timer.start()

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()

            if delta > 0:
                self.zoom_in()
            elif delta < 0:
                self.zoom_out()

            event.accept()
            return

        super().wheelEvent(event)

    # ------------------------------------------------------------------
    # Geçerli sayfa + tembel çizim
    # ------------------------------------------------------------------

    def _on_scrolled(self, _value: int) -> None:
        self._sync_slots()
        self._update_current()
        self._schedule_render()

    def _update_current(self) -> None:
        if not self._sizes:
            return

        center = (
            self.verticalScrollBar().value() + self.viewport().height() // 2
        )

        index = max(
            0,
            min(
                len(self._sizes) - 1,
                bisect_right(self._offsets, center) - 1,
            ),
        )

        if index != self._current:
            self._current = index
            self.current_page_changed.emit(index + 1)

    def _schedule_render(self) -> None:
        if not self._render_timer.isActive():
            self._render_timer.start()

    def _target_width(self, index: int) -> int:
        dpr = self.devicePixelRatioF()

        return min(
            _MAX_RENDER_WIDTH,
            max(1, round(self._sizes[index].width() * dpr)),
        )

    def _near_indexes(self) -> range:
        """Görünür alana en çok bir ekran uzaktaki sayfalar."""
        top = self.verticalScrollBar().value()
        height = self.viewport().height()

        first = max(0, bisect_right(self._offsets, top - height) - 1)
        last = bisect_right(self._offsets, top + 2 * height)

        return range(first, last)

    def _sync_slots(self) -> None:
        near = self._near_indexes()

        for index in [index for index in self._slots if index not in near]:
            self._release_slot(index)

        for index in near:
            if index not in self._slots:
                self._show_slot(index)

    def _show_slot(self, index: int) -> None:
        if self._spare_slots:
            slot = self._spare_slots.pop()
        else:
            slot = PageSlot(self._content)
            slot.clicked.connect(self.page_clicked)

        page_number = index + 1
        slot.set_page_number(page_number)
        slot.set_identity_text(self._identity(index))
        slot.set_selected(page_number in self._selected)
        slot.set_flash(page_number in self._flashing)
        slot.set_pixmap(
            self._images[index][1] if index in self._images else QPixmap()
        )

        self._place_slot(index, slot)
        slot.show()

        self._slots[index] = slot

    def _release_slot(self, index: int) -> None:
        slot = self._slots.pop(index)
        slot.hide()
        self._spare_slots.append(slot)

    def _request_images(self) -> None:
        if self._document is None or not self._sizes:
            return

        viewport_height = self.viewport().height()
        center = self.verticalScrollBar().value() + viewport_height // 2

        def distance(index: int) -> int:
            middle = self._offsets[index] + self._slot_height(index) // 2

            return abs(middle - center)

        self._evict(distance, 3 * viewport_height)
        self._loader.want(
            (index, self._target_size(index))
            for index in sorted(self._slots, key=distance)
            if index not in self._images
            or self._images[index][0] != self._target_width(index)
        )

    def _target_size(self, index: int) -> QSize:
        width = self._target_width(index)
        point_width, point_height = self._point_sizes[index]

        return QSize(width, max(1, round(width * point_height / point_width)))

    def _on_image_ready(self, index: int, image: QImage) -> None:
        # Çizilemeyen sayfa beyaz kalır ve yeniden istenmez.
        pixmap = QPixmap.fromImage(image) if not image.isNull() else QPixmap()
        self._images[index] = (image.width() or self._target_width(index), pixmap)

        if index in self._slots:
            self._slots[index].set_pixmap(pixmap)

    def _evict(self, distance: Callable[[int], int], keep: int) -> None:
        """Ekranda olmayan uzak sayfaların görüntüsünü bırakır."""
        by_distance = sorted(self._images, key=distance)

        for position, index in enumerate(by_distance):
            if index not in self._slots and (
                position >= _MAX_CACHED_PAGES or distance(index) > keep
            ):
                del self._images[index]
