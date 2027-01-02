"""Belge tuvali: sayfaları çizer, fareyi sayfadaki yere çevirir."""

from bisect import bisect_right
from enum import Enum, auto
from typing import NamedTuple

from PySide6.QtCore import (
    QEvent,
    QLineF,
    QPointF,
    QRectF,
    QSize,
    QSizeF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QImage,
    QPainter,
    QPen,
    QPolygonF,
    QTransform,
)
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QWidget

from pdf_reme.application.document_layout.page_layout import PageLayout
from pdf_reme.application.editing.pages import (
    PageId,
    RenderSource,
    SessionPage,
)
from pdf_reme.application.editing.session import AnalyzedPage
from pdf_reme.domain.document.geometry import Box, Point, Quad
from pdf_reme.domain.document.selection import TextSelection
from pdf_reme.domain.document.source import SourceReference
from pdf_reme.presentation.editor.document_search import (
    DocumentSearch,
    Match,
    Span,
)
from pdf_reme.presentation.editor.document_state import DocumentState
from pdf_reme.presentation.editor.drafts import (
    AddedTextDraft,
    Draft,
    ReplacementDraft,
    to_screen,
)
from pdf_reme.presentation.editor.image_drafts import DraftMode, ImageDraft
from pdf_reme.presentation.editor.image_layer import (
    ImageLayer,
    PagePlace,
    Part,
    fills_page,
    is_selectable,
)
from pdf_reme.presentation.editor.page_images import PageImages
from pdf_reme.presentation.editor.page_requests import PageRequests
from pdf_reme.presentation.editor.palette import (
    FOUND,
    FOUND_ACTIVE,
    FOUND_EDGE,
    HOVERED,
    HOVERED_EDGE,
    INK,
    MARK,
    PAPER,
    SELECTED,
    SHADOW,
    WARNING,
    WARNING_PAPER,
)
from pdf_reme.presentation.editor.text_input import TextInput
from pdf_reme.presentation.i18n import get_language_manager

ZOOM_MIN, ZOOM_MAX = 0.25, 4.0
_WHEEL_ZOOM = 1.1
_WHEEL_STEP = 120
# PDF noktası 1/72, ekran birimi 1/96 inçtir.
_POINT_PIXELS = 96 / 72
_PAGE_GAP = 20
_MARGIN = 24
_SIDE_MARGIN = 20
_LINE_STEP = 48
_SHADOWS = ((3, 10), (2, 16), (1, 26))
_CHANNEL = "canvas"
# Yakınlaştırma sürerken her ara boyut çizilmez.
_SHARPEN_DELAY_MS = 60
_NEAR_PAGES = 1
_FRAME_X, _FRAME_Y = 6, 4
_HANDLE = QSize(26, 9)
_GRIP_RADIUS = 1.3
# Çerçeve, kenarına bu kadar yakından tutulur.
_EDGE_REACH = 6
_LIGHT_TEXT = 0.75
_REVEAL_MARGIN = 12
# Bulunan geçiş, çevresi okunacak kadar içeride gösterilir.
_MATCH_MARGIN = 70
_ANY_SIZE = QSize(1, 1)
# Ok tuşlarının görseli kaydırdığı yön, sağa ve yukarı; punto.
_NUDGES = {
    Qt.Key.Key_Left: (-1, 0),
    Qt.Key.Key_Right: (1, 0),
    Qt.Key.Key_Up: (0, 1),
    Qt.Key.Key_Down: (0, -1),
}
_TAB_STEPS = {Qt.Key.Key_Tab: 1, Qt.Key.Key_Backtab: -1}
_BIG_NUDGE = 10


class Tool(Enum):
    SELECT = auto()
    HAND = auto()
    EDIT = auto()
    ADD = auto()
    IMAGE = auto()


class _Drag(Enum):
    PAN = auto()
    SELECT = auto()
    CARET = auto()
    MOVE = auto()
    IMAGE = auto()


class _Marks(NamedTuple):
    layout: PageLayout
    spans: tuple[Span, ...]
    boxes: tuple[tuple[Box | Quad, ...], ...]


class _Measured(NamedTuple):
    """Seçimin, hangi metin düzeninde ölçüldüğüyle birlikte alanları."""

    selection: TextSelection
    layout: PageLayout
    areas: tuple[Box | Quad, ...]


class PageView(QAbstractScrollArea):
    zoom_changed = Signal()
    current_page_changed = Signal()
    # Sayfa kimliği ve seçim; seçim yoksa None.
    text_selected = Signal(object, object)
    drag_finished = Signal()
    # Çift tıklanan sözcük.
    edit_requested = Signal(object, object)
    # Sayfa kimliği ve kullanıcı uzayındaki nokta.
    spot_chosen = Signal(object, object)
    # Sayfa kimliği ve eklenen metnin sırası.
    added_text_chosen = Signal(object, int)
    draft_moved = Signal()
    commit_requested = Signal()
    # Ekrandaki yer ve oradaki metnin altında kalan görsel; yoksa None.
    menu_requested = Signal(object, object)
    # Sağa ve yukarı kayma, punto.
    image_nudged = Signal(float, float)
    # Seçili görselin yeri uygulanmadan tıklanan başka görsel.
    next_image_chosen = Signal(object, int)
    image_deleted = Signal()
    image_applied = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.setObjectName("editorCanvas")
        self.setFrameShape(self.Shape.NoFrame)
        self.viewport().setMouseTracking(True)
        self.verticalScrollBar().setSingleStep(_LINE_STEP)
        self.horizontalScrollBar().setSingleStep(_LINE_STEP)

        self.input = TextInput(self.viewport())
        self.setFocusProxy(self.input)
        self.input.caret_changed.connect(self._on_caret_changed)
        self.input.installEventFilter(self)

        self.tool = Tool.SELECT
        # Belgeyi değiştiren iş sürerken yeni seçim yapılmaz.
        self.is_locked = False
        self._state: DocumentState | None = None
        self._images: PageImages | None = None
        self._sources: PageRequests | None = None
        self._texts: PageRequests | None = None

        self._zoom = 1.0
        self._right_inset = 0
        # Bulunulan sayfanın soldan uzaklığı; yerleşim değişince korunur.
        self._left: float | None = None
        self._tops: list[float] = []
        self._current = 0

        self._selected_page: PageId | None = None
        self._selection: TextSelection | None = None
        self._following: TextSelection | None = None
        self._measured: _Measured | None = None
        self._draft: Draft | None = None
        self.image_layer = ImageLayer(
            lambda page: self._texts.find(page), self
        )
        # Değişen sayfaların, yeni hali çizilene kadar gösterilen eski hali.
        self._previous: dict[PageId, RenderSource] = {}

        self._search: DocumentSearch | None = None
        # Aramanın işaretleri: düzen, geçişler ve alanları.
        self._marks: dict[PageId, _Marks] = {}
        # Sayfası okununca gösterilecek geçiş.
        self._sought: Match | None = None

        self._hover: tuple[PageId, QPolygonF] | None = None
        self._drag: _Drag | None = None
        self._drag_start = QPointF()
        self._drag_page: PageId | None = None
        self._drag_origin: object = None
        # Değişen sayfa okunmadan tıklanan yer; okununca oradaki görsel
        # seçilir.
        self._early_press: tuple[SessionPage, Point] | None = None
        # Belge değişirken tıklanan yer; yeni halinde oradaki görsel seçilir.
        self._locked_press: tuple[PageId, Point] | None = None
        self._is_space_held = False
        self._is_caret_shown = True

        self._sharpen = QTimer(self)
        self._sharpen.setSingleShot(True)
        self._sharpen.setInterval(_SHARPEN_DELAY_MS)
        self._sharpen.timeout.connect(self._request_pages)
        self._blink = QTimer(self)
        self._blink.timeout.connect(self._toggle_caret)

        for bar in (self.verticalScrollBar(), self.horizontalScrollBar()):
            bar.valueChanged.connect(self._on_scrolled)
            # Yalnızca kullanıcının kaydırması; yerleşim değişince gelmez.
            bar.actionTriggered.connect(self._stop_seeking)

    # ------------------------------------------------------------------
    # Belge ve görünüm

    def attach(
        self, images: PageImages, sources: PageRequests, texts: PageRequests
    ) -> None:
        self._images, self._sources, self._texts = images, sources, texts
        images.image_ready.connect(self._update_view)
        sources.ready.connect(self._request_pages)
        texts.ready.connect(self._on_texts_ready)

    def attach_search(self, search: DocumentSearch) -> None:
        self._search = search
        search.changed.connect(self._update_view)
        search.match_chosen.connect(self.show_match)

    def show_match(self, match: Match) -> None:
        """Geçişe gider; sayfa daha okunmadıysa okununca yerini gösterir."""
        layout = self.text_of(match.page_id)

        if layout is None:
            self.show_page(self._state.order.index(match.page_id))
            self._sought = match
            self._request_pages()
            return

        self._sought = None
        page = self._state.pages[match.page_id]
        rect = self._rect_of(match.page_id)
        area = QRectF()

        for box in layout.match_boxes(*match.span):
            area |= _display_shape(page, rect, box).boundingRect()

        self._reveal(
            _grown(area, _MATCH_MARGIN) if not area.isEmpty() else rect
        )
        self._update_view()

    def _on_texts_ready(self) -> None:
        self._update_view()

        if self._sought and self.text_of(self._sought.page_id):
            self.show_match(self._sought)

        if self._early_press is None:
            return

        page, spot = self._early_press

        if self._texts.find(page) is None:
            return

        self._early_press = None
        place = self._place_of(page)
        point = place.map(spot)

        if self._draft is not None or self.is_locked or self._drag:
            return

        if self.image_layer.draft is not None:
            self._choose_next_image(point)
            return

        word, index = self._targets(page, place.rect, point)

        if word is None and index is not None:
            self.image_layer.chosen.emit(page.id, index)

    def set_state(self, state: DocumentState) -> None:
        if self._state is not None:
            self._previous = self._shown_before(state)

        self._state = state
        self._sought = None
        self._early_press = None
        self._hover = None
        self._current = min(self._current, state.page_count - 1)
        self._lay_out()
        self._request_pages()
        self._repeat_locked_press()

    def _repeat_locked_press(self) -> None:
        press, self._locked_press = self._locked_press, None

        if press is not None and press[0] in self._state.pages:
            page_id, spot = press
            self._early_press = self._state.pages[page_id], spot
            # Sayfa değişmediyse zaten okunmuştur.
            QTimer.singleShot(0, self, self._on_texts_ready)

    def _shown_before(
        self, state: DocumentState
    ) -> dict[PageId, RenderSource]:
        shown = {}

        for page_id, page in state.pages.items():
            old = self._state.pages.get(page_id)

            if old is page:
                if page_id in self._previous:
                    shown[page_id] = self._previous[page_id]
            elif old is not None and old.geometry == page.geometry:
                source, _ = self._find_picture(old, _ANY_SIZE)

                if source is not None:
                    shown[page_id] = source

        return shown

    @property
    def zoom(self) -> float:
        return self._zoom

    @property
    def current_position(self) -> int:
        return self._current

    @property
    def draft(self) -> Draft | None:
        return self._draft

    def set_right_inset(self, width: int) -> None:
        """Sağ panel açılınca sayfa, yer varsa olduğu yerde kalır. Panel
        görünümü daralttığında yerleşim zaten yenilenir."""
        self._right_inset = width

    def set_zoom(self, zoom: float, anchor: QPointF | None = None) -> None:
        """`anchor` (varsayılan: görünümün ortası) altındaki nokta yerinde
        kalır."""
        zoom = max(ZOOM_MIN, min(ZOOM_MAX, zoom))

        if self._state is None or zoom == self._zoom:
            return

        view = self.viewport()
        anchor = anchor or QPointF(view.width() / 2, view.height() / 2)
        position = self._nearest(anchor.y())
        before = self._page_rect(position)
        x = (anchor.x() - before.x()) / before.width()
        y = (anchor.y() - before.y()) / before.height()

        self._zoom = zoom
        self._lay_out()
        after = self._page_rect(position)
        self._scroll_by(
            after.x() + x * after.width() - anchor.x(),
            after.y() + y * after.height() - anchor.y(),
        )
        self._sharpen.start()
        self.zoom_changed.emit()

    def fit_width(self) -> None:
        self._fit(self._width_zoom())

    def fit_page(self) -> None:
        height = self._state.page_at(self._current).geometry.physical_size[1]
        room = self.viewport().height() - 2 * _SIDE_MARGIN
        self._fit(
            min(self._width_zoom(), room / (height * _POINT_PIXELS))
        )

    def _stop_seeking(self) -> None:
        """Başka yere giden kullanıcı, okunan sonuca geri çekilmez."""
        self._sought = None

    def show_page(self, position: int) -> None:
        self._stop_seeking()
        self._current = position
        bar = self.verticalScrollBar()
        # Kaydırma, seçilen sayfayı komşusuyla değiştirmesin.
        bar.blockSignals(True)
        bar.setValue(int(self._tops[position] - _MARGIN))
        bar.blockSignals(False)
        self._after_scroll()
        self.current_page_changed.emit()

    @property
    def is_dragging(self) -> bool:
        return self._drag is not None

    def text_of(self, page_id: PageId | None) -> PageLayout | None:
        """Çözümlenmişse sayfanın metin düzeni."""
        found = self.analysis_of(page_id)

        return found.layout if found else None

    def analysis_of(self, page_id: PageId | None) -> AnalyzedPage | None:
        if self._state is None or page_id not in self._state.pages:
            return None

        return self._texts.find(self._state.pages[page_id])

    def visible_center(self) -> Point:
        """Bulunulan sayfanın görünen kısmının ortası."""
        rect = self._page_rect(self._current)
        shown = rect.intersected(QRectF(self.viewport().rect()))
        page = self._state.page_at(self._current)

        return PagePlace(page, rect).spot((shown or rect).center())

    def spot_at(self, point: QPointF) -> tuple[PageId, Point] | None:
        """Görünümdeki noktanın sayfası ve oradaki yeri."""
        position = self._position_at(point)

        if position is None:
            return None

        page = self._state.page_at(position)

        return page.id, PagePlace(page, self._page_rect(position)).spot(point)

    # ------------------------------------------------------------------
    # Seçim ve taslak

    def show_selection(
        self,
        page_id: PageId | None,
        selection: TextSelection | None,
        following: TextSelection | None = None,
    ) -> None:
        self._selected_page = page_id
        self._selection = selection
        self._following = following

        if selection is None:
            self._measured = None

        self._update_view()

    def show_draft(self, draft: Draft | None) -> None:
        self._draft = draft

        if draft is None:
            self._blink.stop()
        else:
            self._hover = None
            self._restart_caret()

        self._request_pages()

    def show_image(self, draft: ImageDraft | None) -> None:
        """Görsel katmanının taslağı değişti."""
        self._hover = None
        self._request_pages()

    def abort_drag(self) -> bool:
        """Sürüklenen görsel yerine döner; sürüklenen yoksa False."""
        if not self.image_layer.is_dragging:
            return False

        self._drag = None
        self.image_layer.abort()
        self._update_cursor()
        self.drag_finished.emit()

        return True

    def _place_of(self, page: SessionPage) -> PagePlace | None:
        """Sayfa belgenin son halindeyse yeri."""
        if self._state.pages.get(page.id) is not page:
            return None

        return PagePlace(page, self._rect_of(page.id))

    # ------------------------------------------------------------------
    # Yerleşim

    def _scale(self) -> float:
        return self._zoom * _POINT_PIXELS

    def _page_size(self, position: int) -> tuple[int, int]:
        width, height = self._state.page_at(position).geometry.physical_size
        scale = self._scale()

        return max(1, round(width * scale)), max(1, round(height * scale))

    def _lay_out(self) -> None:
        if self._state is None:
            return

        self._tops = []
        top, widest = _MARGIN, 0

        for position in range(self._state.page_count):
            width, height = self._page_size(position)
            self._tops.append(top)
            top += height + _PAGE_GAP
            widest = max(widest, width)

        view = self.viewport()
        vertical, horizontal = (
            self.verticalScrollBar(),
            self.horizontalScrollBar(),
        )
        vertical.setPageStep(view.height())
        vertical.setRange(
            0, int(top - _PAGE_GAP + _MARGIN) - view.height()
        )
        horizontal.setPageStep(view.width())
        horizontal.setRange(0, widest + 2 * _SIDE_MARGIN - view.width())
        page = self._page_rect(self._current)
        left = (
            (view.width() - page.width()) / 2
            if self._left is None
            else self._left
        )
        horizontal.setValue(horizontal.value() + round(page.left() - left))
        self._after_scroll()

    def _page_rect(self, position: int) -> QRectF:
        """Sayfanın görünümdeki yeri."""
        width, height = self._page_size(position)
        room = max(
            self.viewport().width(),
            self.horizontalScrollBar().maximum() + self.viewport().width(),
        )
        centered = (room + self._right_inset - width) // 2
        x = max(_SIDE_MARGIN, min(centered, room - width - _SIDE_MARGIN))

        return QRectF(
            x - self.horizontalScrollBar().value(),
            self._tops[position] - self.verticalScrollBar().value(),
            width,
            height,
        )

    def _nearest(self, y: float) -> int:
        """Bu yükseklikteki sayfa; boşluksa üstündeki."""
        found = bisect_right(self._tops, y + self.verticalScrollBar().value())

        return max(0, found - 1)

    def _visible(self) -> range:
        if self._state is None:
            return range(0)

        return range(
            self._nearest(0), self._nearest(self.viewport().height()) + 1
        )

    def _position_at(self, point: QPointF) -> int | None:
        if self._state is None:
            return None

        position = self._nearest(point.y())

        return (
            position if self._page_rect(position).contains(point) else None
        )

    def _rect_of(self, page_id: PageId) -> QRectF:
        return self._page_rect(self._state.order.index(page_id))

    def _width_zoom(self) -> float:
        width = self._state.page_at(self._current).geometry.physical_size[0]
        room = self.viewport().width() - 2 * _MARGIN

        return room / (width * _POINT_PIXELS)

    def _fit(self, zoom: float) -> None:
        self.set_zoom(zoom)
        page = self._page_rect(self._current)
        self._scroll_by(page.center().x() - self.viewport().width() / 2, 0)
        self.show_page(self._current)

    def _scroll_by(self, x: float, y: float) -> None:
        for bar, distance in (
            (self.horizontalScrollBar(), x),
            (self.verticalScrollBar(), y),
        ):
            bar.setValue(bar.value() + round(distance))

    def _working_area(self) -> QRectF:
        """Yazılan, seçili olan metnin veya görselin görünümdeki yeri; yoksa
        boş."""
        image = self.image_layer.draft

        if image and (place := self._place_of(image.page)):
            return place.shape(image.placement.outline).boundingRect()

        if self._draft and self._draft.page.id in self._state.order:
            frame = self._draft.frame(self._rect_of(self._draft.page.id))

            return frame.mapRect(self._draft.lines.box)

        if self._selection and self._selected_page in self._state.order:
            return QPolygonF(
                [
                    point
                    for shape in self._shapes(
                        self._state.pages[self._selected_page],
                        self._rect_of(self._selected_page),
                        self._selection,
                    )
                    for point in shape
                ]
            ).boundingRect()

        return QRectF()

    def _reveal(self, area: QRectF) -> None:
        """Alanı görünüme sığdıracak en kısa kaydırmayı yapar."""
        view = self.viewport()
        self._scroll_by(
            _overflow(area.left(), area.right(), view.width()),
            _overflow(area.top(), area.bottom(), view.height()),
        )

    def reveal_selection(self) -> None:
        self._reveal(self._working_area())

    def _reveal_caret(self) -> None:
        if (
            self._drag is None
            and self._draft
            and self._draft.page.id in self._state.order
        ):
            frame = self._draft.frame(self._rect_of(self._draft.page.id))
            line = self._caret_line(frame, 1)
            self._reveal(QRectF(line.p1(), line.p2()).normalized())

    def _on_scrolled(self) -> None:
        if self._state is None:
            return

        middle = self._nearest(self.viewport().height() / 2)

        if middle != self._current:
            self._current = middle
            self.current_page_changed.emit()

        self._after_scroll()

    def _after_scroll(self) -> None:
        self._left = self._page_rect(self._current).left()
        self._place_input()
        self._update_view()

        if not self._sharpen.isActive():
            self._sharpen.start()

    # ------------------------------------------------------------------
    # Görüntüler

    def _pictures(self, page: SessionPage) -> list[RenderSource]:
        """Sayfanın çizilebileceği dosyalar, yeğlenen önce: taslağın
        önizlemesi hazır değilse sayfanın belgedeki hali gösterilir."""
        own = page.source or self._sources.find(page)
        image = self.image_layer.draft
        previous = self._previous.get(page.id)

        if image is not None and image.page is page:
            sources = image.pictures(own)
        else:
            is_drafted = self._draft is not None and self._draft.page is page
            sources = [
                *(self._draft.pictures if is_drafted else ()),
                *([own] if own else ()),
            ]

        return [*sources, *([previous] if previous else ())]

    def _find_picture(
        self, page: SessionPage, size: QSize
    ) -> tuple[RenderSource | None, QImage | None]:
        """Sayfanın çizilmiş olan ilk dosyası ve görüntüsü."""
        for source in self._pictures(page):
            image = self._images.find(source, size)

            if image is not None:
                return source, image

        return None, None

    def _shows_answer(self, draft: Draft) -> bool:
        """Sayfa, taslağın şu anki haliyle mi çiziliyor?"""
        preview = draft.current_preview

        return preview is not None and (
            self._images.find(preview.source, _ANY_SIZE) is not None
        )

    def _pixels(self, position: int) -> QSize:
        width, height = self._page_size(position)
        ratio = self.devicePixelRatioF()

        return QSize(round(width * ratio), round(height * ratio))

    def _request_pages(self) -> None:
        if self._state is None:
            return

        visible = self._visible()
        near = [
            position
            for position in (
                *visible,
                *range(visible.stop, visible.stop + _NEAR_PAGES),
                *range(visible.start - _NEAR_PAGES, visible.start),
            )
            if 0 <= position < self._state.page_count
        ]
        pages = [self._state.page_at(position) for position in near]
        # Görünmeyen sayfanın düzeni, işaretleri yüzünden bellekte kalmasın.
        shown = {page.id for page in pages}
        self._marks = {
            page_id: marks
            for page_id, marks in self._marks.items()
            if page_id in shown
        }
        self._sources.want(
            _CHANNEL, [page for page in pages if page.source is None]
        )
        self._images.want(
            _CHANNEL,
            [
                (source, self._pixels(position))
                for position, page in zip(near, pages, strict=True)
                for source in self._pictures(page)[:1]
            ]
            # Sürükleme, görselin altı çizilmiş olarak başlar.
            + [
                (self.image_layer.draft.backdrop, self._pixels(position))
                for position, page in zip(near, pages, strict=True)
                if self._has_backdrop(page)
            ],
        )

        if self._state.can_read_text:
            selected = self._state.pages.get(self._selected_page)
            wanted = [self._state.page_at(position) for position in visible]

            if selected and selected not in wanted:
                wanted.append(selected)

            self._texts.want(_CHANNEL, wanted)

        self._update_view()

    def _has_backdrop(self, page: SessionPage) -> bool:
        draft = self.image_layer.draft

        return (
            draft is not None
            and draft.page is page
            and draft.backdrop is not None
        )

    # ------------------------------------------------------------------
    # Çizim

    def _update_view(self, *_: object) -> None:
        self.viewport().update()

    def paintEvent(self, event: object) -> None:
        if self._state is None:
            return

        painter = QPainter(self.viewport())
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        # Kırpma alanı gölgenin payını da içerir.
        area = QRectF(event.rect()).adjusted(-5, -5, 5, 5)

        for position in self._visible():
            rect = self._page_rect(position)

            if rect.intersects(area):
                self._paint_page(painter, position, rect)

        if self._shows_focus():
            painter.setPen(QPen(MARK, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self.viewport().rect().adjusted(1, 1, -1, -1))

    def _paint_page(
        self, painter: QPainter, position: int, rect: QRectF
    ) -> None:
        page = self._state.page_at(position)
        painter.setPen(Qt.PenStyle.NoPen)

        for grow, alpha in _SHADOWS:
            color = QColor(SHADOW)
            color.setAlpha(alpha)
            painter.setBrush(color)
            painter.drawRoundedRect(
                rect.adjusted(-grow, 1, grow, grow + 2), 3, 3
            )

        painter.fillRect(rect, PAPER)
        source, image = self._find_picture(page, self._pixels(position))

        if image is not None:
            painter.drawImage(rect, image)
        elif any(map(self._images.is_broken, self._pictures(page))):
            painter.setPen(QColor(INK))
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignCenter,
                get_language_manager().tr("edit.canvas.broken_page"),
            )

        if self._search and not (self._draft and self._draft.page is page):
            self._paint_matches(painter, page, rect)

        if self._hover and self._hover[0] == page.id:
            painter.setPen(QPen(HOVERED_EDGE, 1))
            painter.setBrush(HOVERED)
            painter.drawPolygon(self._hover[1])

        if self._draft and self._draft.page is page:
            self._paint_draft(painter, rect)
        elif self._selection and self._selected_page == page.id:
            self._paint_selection(painter, page, rect)

        self.image_layer.paint(painter, PagePlace(page, rect), source)

    def _paint_matches(
        self, painter: QPainter, page: SessionPage, rect: QRectF
    ) -> None:
        """Etkin geçiş yalnızca renkle değil çerçevesiyle de ayrılır."""
        spans = self._search.spans_on(page)
        layout = self.text_of(page.id) if spans else None

        if layout is None:
            self._marks.pop(page.id, None)
            return

        known = self._marks.get(page.id)

        if not known or known.layout is not layout or known.spans is not spans:
            known = self._marks[page.id] = _Marks(
                layout,
                spans,
                tuple(layout.match_boxes(*span) for span in spans),
            )

        active = self._search.active
        active_span = (
            active.span if active and active.page_id == page.id else None
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(FOUND)

        for span, boxes in zip(spans, known.boxes, strict=True):
            if span != active_span:
                for box in boxes:
                    painter.drawPolygon(_display_shape(page, rect, box))

        if active_span in spans:
            painter.setPen(QPen(FOUND_EDGE, 2))
            painter.setBrush(FOUND_ACTIVE)

            for box in known.boxes[spans.index(active_span)]:
                painter.drawPolygon(_display_shape(page, rect, box))

    def _paint_selection(
        self, painter: QPainter, page: SessionPage, rect: QRectF
    ) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(SELECTED)

        for shape in self._shapes(page, rect, self._selection):
            painter.drawPolygon(shape)

        self._paint_following(painter, page, rect)

    def _paint_following(
        self, painter: QPainter, page: SessionPage, rect: QRectF
    ) -> None:
        """Yeni metne göre kayacak yazının altı kesik çizgilidir."""
        if not self._following:
            return

        painter.setPen(QPen(WARNING, 1.4, Qt.PenStyle.DashLine))
        to_view = to_screen(page.geometry, rect)

        for glyph in self._following.glyphs:
            painter.drawLine(
                to_view.map(_line(glyph.quad.bottom_left)),
                to_view.map(_line(glyph.quad.bottom_right)),
            )

    def _shapes(
        self, page: SessionPage, rect: QRectF, selection: TextSelection
    ) -> list[QPolygonF]:
        layout = self.text_of(page.id)

        if layout is None:
            return []

        # Kaydırırken her kare, aynı seçimi yeniden ölçmesin.
        measured = self._measured

        if (
            measured is None
            or measured.selection is not selection
            or measured.layout is not layout
        ):
            measured = _Measured(
                selection, layout, layout.selection_box(selection)
            )
            self._measured = measured

        return [_display_shape(page, rect, area) for area in measured.areas]

    def _paint_draft(self, painter: QPainter, rect: QRectF) -> None:
        draft = self._draft

        if isinstance(draft, ReplacementDraft):
            self._paint_replacement(painter, draft, rect)
        else:
            self._paint_added(painter, draft, rect)

    def _paint_replacement(
        self, painter: QPainter, draft: ReplacementDraft, rect: QRectF
    ) -> None:
        frame = draft.frame(rect)
        lines = draft.lines
        is_refused = draft.error is not None
        # Belgedeki hali değişmediyse veya yenisi çizildiyse üstü örtülmez.
        is_real = not draft.has_changes or self._shows_answer(draft)
        scale = draft.shown_scale if is_real else 1
        width = lines.width * scale
        box = QRectF(0, 0, width, lines.line_height)
        color = QColor(draft.color)

        if is_real:
            moved = frame.map(QLineF(0, 0, draft.shift, 0))
            painter.save()
            painter.translate(moved.dx(), moved.dy())
            self._paint_following(painter, draft.page, rect)
            painter.restore()
            painter.setBrush(Qt.BrushStyle.NoBrush)
        else:
            box.setWidth(max(width, draft.old_width))
            painter.setBrush(
                QColor(INK)
                if color.lightnessF() > _LIGHT_TEXT
                else WARNING_PAPER
                if is_refused
                else PAPER
            )

        edge = WARNING if is_refused else MARK
        painter.setPen(QPen(edge, 1.3))
        painter.drawPolygon(frame.map(QPolygonF(box)))
        self._paint_marked(painter, frame, scale)

        if not is_real:
            painter.save()
            painter.setTransform(frame, True)
            painter.setPen(color)
            lines.paint(painter)
            painter.restore()

        self._paint_caret(painter, frame, scale, edge)

    def _paint_added(
        self, painter: QPainter, draft: AddedTextDraft, rect: QRectF
    ) -> None:
        frame = draft.frame(rect)
        unit = _unit(frame)
        box = _framed(draft.lines.box, unit)
        edge = WARNING if draft.error is not None else MARK

        if not self._shows_answer(draft):
            painter.save()
            painter.setTransform(frame, True)
            painter.setPen(QColor(draft.color))
            draft.lines.paint(painter)
            painter.restore()

        painter.setPen(QPen(edge, 1.3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolygon(frame.map(QPolygonF(box)))
        self._paint_marked(painter, frame, 1)
        self._paint_caret(painter, frame, 1, edge)

        painter.save()
        painter.setTransform(frame, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(edge)
        handle = _handle(box, unit)
        painter.drawRoundedRect(
            handle, handle.height() / 2, handle.height() / 2
        )
        painter.setBrush(PAPER)

        for offset in (-5, 0, 5):
            painter.drawEllipse(
                handle.center() + QPointF(offset / unit, 0),
                _GRIP_RADIUS / unit,
                _GRIP_RADIUS / unit,
            )

        painter.restore()

    def _paint_marked(
        self, painter: QPainter, frame: QTransform, scale: float
    ) -> None:
        """Taslağın içinde seçili harfler."""
        start, end = sorted(self.input.caret)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(SELECTED)

        for box in self._draft.lines.selection_boxes(start, end):
            stretched = QRectF(
                box.x() * scale, box.y(), box.width() * scale, box.height()
            )
            painter.drawPolygon(frame.map(QPolygonF(stretched)))

    def _paint_caret(
        self, painter: QPainter, frame: QTransform, scale: float, edge: QColor
    ) -> None:
        if self._is_caret_shown:
            painter.setPen(QPen(edge, 2))
            painter.drawLine(self._caret_line(frame, scale))

    def _caret_line(self, frame: QTransform, scale: float) -> QLineF:
        lines = self._draft.lines
        top = lines.caret(self.input.caret[1])
        x = top.x() * scale

        return frame.map(
            QLineF(x, top.y(), x, top.y() + lines.line_height)
        )

    def _shows_focus(self) -> bool:
        return (
            self._draft is None
            and self._selection is None
            and self.image_layer.draft is None
            and self.input.hasFocus()
            and self.window().testAttribute(
                Qt.WidgetAttribute.WA_KeyboardFocusChange
            )
        )

    # ------------------------------------------------------------------
    # İmleç

    def _toggle_caret(self) -> None:
        self._is_caret_shown = not self._is_caret_shown
        self._update_view()

    def _restart_caret(self) -> None:
        self._is_caret_shown = True
        half = QApplication.cursorFlashTime() // 2

        if half > 0:
            self._blink.start(half)

    def _on_caret_changed(self) -> None:
        if self._draft is not None:
            self._restart_caret()

            self._reveal_caret()
            self._place_input()
            self._update_view()

    def _place_input(self) -> None:
        """Giriş yönteminin penceresi yazının yanında açılsın."""
        if self._draft and self._draft.page.id in self._state.order:
            frame = self._draft.frame(self._rect_of(self._draft.page.id))
            line = self._caret_line(frame, 1)
            self.input.setGeometry(
                int(line.x1()), int(line.y1()), 2, max(1, int(line.length()))
            )
        else:
            self.input.setGeometry(0, 0, 2, 1)

    # ------------------------------------------------------------------
    # Fare

    def mousePressEvent(self, event: object) -> None:
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        point = event.position()
        self._early_press = None
        self._sought = None

        if self._pans(event.button()):
            self._start_drag(_Drag.PAN, event.globalPosition())
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            return

        if self._state is None:
            return

        if self.is_locked:
            if event.button() == Qt.MouseButton.LeftButton:
                self._press_locked(point)
        elif event.button() == Qt.MouseButton.RightButton:
            self._open_menu(point)
        elif event.button() == Qt.MouseButton.LeftButton:
            if self._draft is not None:
                self._press_draft(event)
            elif self.input.is_drafting:
                # Motor seçimi daha anlamadı; yazılanlar yine de uygulanır.
                self.commit_requested.emit()
            elif not self._press_image_draft(point):
                self._press_page(point)

    def _press_draft(self, event: object) -> None:
        point = event.position()
        part = self._draft_part(point)

        if part is _Drag.MOVE:
            self._start_move(point)
        elif part is _Drag.CARET:
            self._start_drag(_Drag.CARET, point)
            self.input.place_caret(
                self._caret_at(point),
                extend=bool(
                    event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                ),
            )
        else:
            self.commit_requested.emit()

    def _press_image_draft(self, point: QPointF) -> bool:
        """Tutamaçlar ve uygulanmayı bekleyen görsel, sayfadaki her şeyden
        önce gelir. Basış burada kullanıldıysa True."""
        draft = self.image_layer.draft
        place = self._place_of(draft.page) if draft else None

        if place is None:
            return False

        is_open = draft.is_waiting or draft.has_changes
        part = self.image_layer.part_at(place, point)

        if part in (Part.HANDLE, Part.TURN) or (
            is_open and self.image_layer.holds(place, point)
        ):
            self._start_image_drag(place, point)
            return True

        if is_open and not self._choose_next_image(point):
            self.commit_requested.emit()

        return is_open

    def lock(self) -> None:
        self.is_locked = True
        self._locked_press = None

    def forget_press(self) -> None:
        """Tıklama başka yoldan yerine getirilecek."""
        self._locked_press = None

    def _press_locked(self, point: QPointF) -> None:
        spot = self.spot_at(point)
        draft = self.image_layer.draft
        place = self._place_of(draft.page) if draft else None
        self._locked_press = None

        # Silinmekte olan görselin altındaki, istenmeden seçilmesin.
        if place is None or not self.image_layer.holds(place, point):
            self._locked_press = spot

        self._choose_next_image(point)

    def _choose_next_image(self, point: QPointF) -> bool:
        draft = self.image_layer.draft
        position = self._position_at(point)

        if draft is None or draft.is_waiting or position is None:
            return False

        page = self._state.page_at(position)
        place = PagePlace(page, self._page_rect(position))
        word, index = self._targets(page, place.rect, point)

        if (
            word is not None
            or index is None
            or (page.id == draft.page.id and index == draft.selection.index)
        ):
            return False

        self.next_image_chosen.emit(page.id, index)

        return True

    def _start_image_drag(
        self, place: PagePlace, point: QPointF, *, is_new: bool = False
    ) -> None:
        if self.image_layer.start(place, point, is_new=is_new):
            self._start_drag(_Drag.IMAGE, point)

    def _press_page(self, point: QPointF) -> None:
        position = self._position_at(point)
        self._drag_page = None

        if position is None:
            self.text_selected.emit(None, None)
            return

        page = self._state.page_at(position)
        rect = self._page_rect(position)
        index = self._added_text_at(page, rect, point)

        if index is not None:
            self.added_text_chosen.emit(page.id, index)

            if self._draft is not None:
                self._start_move(point)
        elif self.tool is Tool.ADD:
            spot = to_screen(page.geometry, rect).inverted()[0].map(point)
            self.spot_chosen.emit(page.id, Point(spot.x(), spot.y()))
        elif self.image_layer.carried is not None:
            self.image_layer.start_span(PagePlace(page, rect), point)
            self._start_drag(_Drag.IMAGE, point)
        else:
            display = _display_point(page, rect, point)
            word, image = self._targets(page, rect, point)

            if word is None and image is not None:
                self._press_image(PagePlace(page, rect), point, image)
                return

            if self._texts.find(page) is None:
                self._early_press = page, PagePlace(page, rect).spot(point)

            if self.text_of(page.id) is not None:
                self._start_drag(_Drag.SELECT, point)
                self._drag_page = page.id
                self._drag_origin = display

            self.text_selected.emit(
                page.id, word if self.tool is Tool.EDIT else None
            )

    def _press_image(
        self, place: PagePlace, point: QPointF, index: int
    ) -> None:
        draft = self.image_layer.draft
        is_new = (
            draft is None
            or draft.page is not place.page
            or draft.selection.index != index
        )

        if is_new:
            # Seçimin açtığı panel, görseli imlecin altından kaydırmasın.
            self._drag = _Drag.IMAGE
            self.text_selected.emit(place.page.id, None)
            self.image_layer.chosen.emit(place.page.id, index)
            self._drag = None

        self._start_image_drag(place, point, is_new=is_new)

        if is_new and not self.is_dragging:
            self.drag_finished.emit()

    def _targets(
        self, page: SessionPage, rect: QRectF, point: QPointF
    ) -> tuple[TextSelection | None, int | None]:
        """Noktadaki sözcük ve görsel. Üstünü görselin örttüğü sözcük yoktur;
        taranmış sayfanın metni ise görselinin altında da seçilir."""
        found = self._texts.find(page)

        if found is None:
            return None, None

        place = PagePlace(page, rect)
        word = found.layout.word_at(place.spot(point))
        index = (
            self.image_layer.image_at(place, point)
            if self._state.text_restriction is None
            else None
        )

        if word is not None and index is not None:
            image = found.images[index]

            if (
                self.tool is not Tool.EDIT
                and _paint_order(image.occurrence.source)
                > _paint_order(word.glyphs[0].source)
                and not fills_page(image, page)
            ):
                word = None

        return word, index

    def mouseMoveEvent(self, event: object) -> None:
        point = event.position()

        if self._drag is _Drag.PAN:
            moved = self._drag_start - event.globalPosition()
            self._drag_start = event.globalPosition()
            self._scroll_by(moved.x(), moved.y())
        elif self._drag is _Drag.SELECT:
            moved = (point - self._drag_start).manhattanLength()

            # Tıklarken elin titremesi harf seçmesin.
            if self._selection or moved >= QApplication.startDragDistance():
                self._extend_selection(point)
        elif self._drag is _Drag.CARET and self._draft:
            self.input.place_caret(self._caret_at(point), extend=True)
        elif self._drag is _Drag.MOVE and self._draft:
            self._move_draft(point)
        elif self._drag is _Drag.IMAGE:
            self._drag_image(point, event.modifiers())
        else:
            self._hover_at(point)

    def mouseReleaseEvent(self, _event: object) -> None:
        was_dragging = self.is_dragging
        drag, self._drag = self._drag, None

        if drag is _Drag.IMAGE:
            self.image_layer.release()

        self._update_cursor()

        if was_dragging:
            self.drag_finished.emit()

    def mouseDoubleClickEvent(self, event: object) -> None:
        point = event.position()

        if (
            self.is_locked
            or event.button() != Qt.MouseButton.LeftButton
            or self.tool not in (Tool.SELECT, Tool.EDIT)
            or self._pans(event.button())
        ):
            return

        if self._draft is not None:
            if self._draft_part(point) is _Drag.CARET:
                self.input.select_word(self._caret_at(point))

            return

        # İlk tıklama paneli açıp sayfayı kaydırmış olabilir: sözcük, imlecin
        # şimdiki yerine göre değil ilk basılan yere göre bulunur.
        layout = self.text_of(self._drag_page)
        word = layout and layout.word_at(self._drag_origin)

        if word:
            self.edit_requested.emit(self._drag_page, word)

    def _drag_image(
        self, point: QPointF, modifiers: Qt.KeyboardModifier
    ) -> None:
        layer = self.image_layer

        if layer.carried is not None:
            position = self._nearest(self._drag_start.y())
            page = self._state.page_at(position)
        else:
            page = layer.draft.page

        layer.drag(PagePlace(page, self._rect_of(page.id)), point, modifiers)
        self._update_view()

    def leaveEvent(self, _event: object) -> None:
        self.image_layer.forget_aim()
        self._update_view()
        self._set_hover(None)

    def wheelEvent(self, event: object) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            steps = event.angleDelta().y() / _WHEEL_STEP
            self.set_zoom(self._zoom * _WHEEL_ZOOM**steps, event.position())
            event.accept()
        else:
            self._sought = None
            super().wheelEvent(event)

    def _pans(self, button: Qt.MouseButton) -> bool:
        return button == Qt.MouseButton.MiddleButton or (
            button == Qt.MouseButton.LeftButton
            and (self.tool is Tool.HAND or self._is_space_held)
        )

    def _start_drag(self, drag: _Drag, point: QPointF) -> None:
        self._drag = drag
        self._drag_start = point

    def _start_move(self, point: QPointF) -> None:
        self._start_drag(_Drag.MOVE, point)
        self._drag_origin = self._draft.position

    def _extend_selection(self, point: QPointF) -> None:
        page = self._state.pages.get(self._drag_page)
        layout = page and self.text_of(page.id)

        if not layout:
            return

        found = layout.select_between(
            self._drag_origin,
            _display_point(page, self._rect_of(page.id), point),
        )

        if found and (
            self._selection is None or found.glyphs != self._selection.glyphs
        ):
            self.text_selected.emit(page.id, found)

    def _move_draft(self, point: QPointF) -> None:
        draft = self._draft
        rect = self._rect_of(draft.page.id)
        back = to_screen(draft.page.geometry, rect).inverted()[0]
        moved = back.map(point) - back.map(self._drag_start)
        draft.position = Point(
            self._drag_origin.x + moved.x(), self._drag_origin.y + moved.y()
        )
        self.draft_moved.emit()
        self._update_view()

    def _open_menu(self, point: QPointF) -> None:
        """Seçili olmayan sözcük veya görsel önce seçilir."""
        image = self.image_layer.draft
        below = None

        if not self.input.is_drafting and not (
            image and (image.is_waiting or image.has_changes)
        ):
            position = self._position_at(point)

            if position is None:
                return

            page = self._state.page_at(position)
            place = PagePlace(page, self._page_rect(position))
            word, index = self._targets(page, place.rect, point)

            if word is not None:
                below = None if index is None else (page.id, index)
                glyph = self.text_of(page.id).glyph_at(
                    _display_point(page, place.rect, point)
                )

                if not (self._selection and glyph in self._selection.glyphs):
                    self.text_selected.emit(page.id, word)
            elif index is None:
                return
            else:
                if image is None or not self.image_layer.holds(place, point):
                    self.text_selected.emit(page.id, None)
                    self.image_layer.chosen.emit(page.id, index)
                else:
                    index = image.selection.index

                behind = self.image_layer.image_at(place, point, under=index)
                below = None if behind is None else (page.id, behind)

        self.menu_requested.emit(
            self.viewport().mapToGlobal(point.toPoint()), below
        )

    def _added_text_at(
        self, page: SessionPage, rect: QRectF, point: QPointF
    ) -> int | None:
        placed = self._state.added_texts.get(page.id, ())

        for index in reversed(range(len(placed))):
            shape = _user_shape(page, rect, placed[index].box)

            if shape.containsPoint(point, Qt.FillRule.WindingFill):
                return index

        return None

    def _draft_part(self, point: QPointF) -> _Drag | None:
        draft = self._draft
        frame = draft.frame(self._rect_of(draft.page.id))
        spot = frame.inverted()[0].map(point)
        unit = _unit(frame)

        if isinstance(draft, ReplacementDraft):
            lines = draft.lines
            width = max(lines.width, draft.old_width)
            box = QRectF(0, 0, width, lines.line_height)

            return (
                _Drag.CARET
                if _grown(box, _EDGE_REACH / unit).contains(spot)
                else None
            )

        box = _framed(draft.lines.box, unit)

        if draft.lines.box.contains(spot):
            return _Drag.CARET

        if _grown(box, _EDGE_REACH / unit).contains(spot):
            return _Drag.MOVE

        return None

    def _caret_at(self, point: QPointF) -> int:
        draft = self._draft
        frame = draft.frame(self._rect_of(draft.page.id))
        spot = frame.inverted()[0].map(point)

        if isinstance(draft, ReplacementDraft):
            spot.setX(spot.x() / (draft.shown_scale or 1))

        return draft.lines.position_at(spot)

    def _hover_at(self, point: QPointF) -> None:
        shape = None
        cursor = Qt.CursorShape.ArrowCursor
        position = self._position_at(point)

        if self.tool is Tool.HAND or self._is_space_held:
            cursor = Qt.CursorShape.OpenHandCursor
        elif self._draft is not None:
            cursor = {
                _Drag.MOVE: Qt.CursorShape.SizeAllCursor,
                _Drag.CARET: Qt.CursorShape.IBeamCursor,
            }.get(self._draft_part(point), cursor)
        elif (held := self._image_cursor(point)) is not None:
            cursor = held
        elif position is not None:
            page = self._state.page_at(position)
            rect = self._page_rect(position)
            index = self._added_text_at(page, rect, point)

            if index is not None:
                cursor = Qt.CursorShape.PointingHandCursor
                placed = self._state.added_texts[page.id][index]
                shape = page.id, _user_shape(page, rect, placed.box)
            elif self.tool is Tool.ADD:
                cursor = Qt.CursorShape.CrossCursor
            elif self.image_layer.carried is not None:
                cursor = Qt.CursorShape.CrossCursor
                self.image_layer.aim(PagePlace(page, rect), point)
                self._update_view()
            else:
                word, image = self._targets(page, rect, point)
                line = self._line_at(page, rect, point) if word else None

                if word is None and image is not None:
                    cursor = Qt.CursorShape.PointingHandCursor
                    shape = (
                        page.id,
                        self.image_layer.outline(PagePlace(page, rect), image),
                    )
                elif line is not None:
                    cursor = Qt.CursorShape.IBeamCursor

                    if self.tool is Tool.EDIT:
                        shape = (
                            page.id,
                            _display_shape(page, rect, line.box),
                        )

        self.viewport().setCursor(cursor)
        self._set_hover(shape)

    def _image_cursor(
        self, point: QPointF
    ) -> QCursor | Qt.CursorShape | None:
        """Seçili görselin üstünde veya tutamacındaysa imleç."""
        draft = self.image_layer.draft
        place = self._place_of(draft.page) if draft else None

        if place is None:
            return None

        if draft.mode is DraftMode.SELECTED and not draft.has_changes:
            # Üstündeki metin ve başka görseller seçilebilir kalır.
            part = self.image_layer.part_at(place, point)
            word, index = self._targets(place.page, place.rect, point)

            if part is Part.INSIDE and (
                word is not None or index != draft.selection.index
            ):
                return None

        return self.image_layer.cursor_at(place, point)

    def _line_at(
        self, page: SessionPage, rect: QRectF, point: QPointF
    ) -> object | None:
        layout = self.text_of(page.id)
        glyph = layout and layout.glyph_at(_display_point(page, rect, point))

        if not glyph:
            return None

        return next(
            (line for line in layout.lines if glyph in line.glyphs), None
        )

    def _set_hover(self, hover: tuple[PageId, QPolygonF] | None) -> None:
        if hover != self._hover:
            self._hover = hover
            self._update_view()

    def _update_cursor(self) -> None:
        self._hover_at(QPointF(self.viewport().mapFromGlobal(QCursor.pos())))

    # ------------------------------------------------------------------
    # Klavye ve pencere

    def set_tool(self, tool: Tool) -> None:
        self.tool = tool
        self._update_view()
        self._update_cursor()

    def keyPressEvent(self, event: object) -> None:
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._is_space_held = True
                self._update_cursor()
        elif self.image_layer.draft is not None and self._press_image_key(
            event
        ):
            return
        elif event.key() in (Qt.Key.Key_Home, Qt.Key.Key_End):
            bar = self.verticalScrollBar()
            is_home = event.key() == Qt.Key.Key_Home
            bar.triggerAction(
                bar.SliderAction.SliderToMinimum
                if is_home
                else bar.SliderAction.SliderToMaximum
            )
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._select_first(
                is_image=bool(
                    event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                )
            )
        else:
            super().keyPressEvent(event)

    def _select_first(self, *, is_image: bool) -> None:
        """Bulunulan sayfanın ilk sözcüğü veya görseli."""
        found = self.analysis_of(self._state.page_at(self._current).id)

        if found is None or self.is_locked or self.input.is_drafting:
            return

        page_id = self._state.page_at(self._current).id

        if is_image:
            images = self._selectable_images(page_id)

            if images:
                self.text_selected.emit(page_id, None)
                self.image_layer.chosen.emit(page_id, images[0])
                self.reveal_selection()
        elif found.layout.words:
            self.text_selected.emit(
                page_id, found.layout.words_between(0, 0)
            )
            self.reveal_selection()

    def _selectable_images(self, page_id: PageId) -> list[int]:
        found = self.analysis_of(page_id)

        if found is None or self._state.text_restriction is not None:
            return []

        return [
            index
            for index, image in enumerate(found.images)
            if is_selectable(image)
        ]

    def _step_image(self, step: int) -> bool:
        """Sayfadaki önceki veya sonraki görsel. Yoksa False: odak tuvalden
        çıkar."""
        draft = self.image_layer.draft

        if draft is None or draft.is_waiting or draft.selection is None:
            return False

        page_id = draft.page.id
        images = self._selectable_images(page_id)

        if draft.selection.index not in images:
            return False

        place = images.index(draft.selection.index) + step

        if not 0 <= place < len(images):
            return False

        self.next_image_chosen.emit(page_id, images[place])
        outline = self.image_layer.outline(
            self._place_of(draft.page), images[place]
        )
        self._reveal(outline.boundingRect())

        return True

    def _press_image_key(self, event: object) -> bool:
        key = event.key()

        if key in _NUDGES:
            is_big = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            step = _BIG_NUDGE if is_big else 1
            x, y = _NUDGES[key]
            self.image_nudged.emit(x * step, y * step)
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.image_deleted.emit()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.image_applied.emit()
        else:
            return False

        return True

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyRelease and (
            event.key() == Qt.Key.Key_Space and not event.isAutoRepeat()
        ):
            self._release_space()
        elif (
            event.type() == QEvent.Type.KeyPress
            and event.key() in _TAB_STEPS
            and self._step_image(_TAB_STEPS[event.key()])
        ):
            return True
        elif event.type() == QEvent.Type.FocusOut:
            self._release_space()
            self._update_view()
        elif event.type() == QEvent.Type.FocusIn:
            self._update_view()

        return super().eventFilter(watched, event)

    def _release_space(self) -> None:
        if self._is_space_held:
            self._is_space_held = False
            self._update_cursor()

    def resizeEvent(self, event: object) -> None:
        if self._state is None:
            return

        # Sağ panel açılınca üzerinde çalışılan yazı onun altında kalmasın.
        was_shown = QRectF(QPointF(), QSizeF(event.oldSize())).intersects(
            self._working_area()
        )
        self._lay_out()

        if was_shown:
            self._reveal(self._working_area())
            self._reveal_caret()

    def scrollContentsBy(self, _x: int, _y: int) -> None:
        self._update_view()


def _overflow(start: float, end: float, room: int) -> float:
    """Aralığın, kenar payıyla birlikte görünümden taştığı kadarı."""
    if start < _REVEAL_MARGIN:
        return start - _REVEAL_MARGIN

    # Sığmayan aralıkta başı görünür kalır.
    return max(
        0, min(end - room + _REVEAL_MARGIN, start - _REVEAL_MARGIN)
    )


def _paint_order(source: SourceReference) -> tuple[int, ...]:
    """Sonra çizilen daha büyüktür; formun içindekiler formun yerindedir."""
    return *source.form_path, source.instruction


def _line(point: Point) -> QPointF:
    return QPointF(point.x, point.y)


def _user_shape(page: SessionPage, rect: QRectF, quad: object) -> QPolygonF:
    to_view = to_screen(page.geometry, rect)

    return QPolygonF([to_view.map(_line(corner)) for corner in quad.corners])


def _display_shape(
    page: SessionPage, rect: QRectF, area: object
) -> QPolygonF:
    """Sayfanın dik duran (y yukarı) uzayındaki alan."""
    width, height = page.geometry.display_size
    x_scale, y_scale = rect.width() / width, rect.height() / height
    corners = (
        (
            Point(area.left, area.top),
            Point(area.right, area.top),
            Point(area.right, area.bottom),
            Point(area.left, area.bottom),
        )
        if isinstance(area, Box)
        else area.corners
    )

    return QPolygonF(
        [
            QPointF(
                rect.x() + corner.x * x_scale,
                rect.y() + (height - corner.y) * y_scale,
            )
            for corner in corners
        ]
    )


def _display_point(page: SessionPage, rect: QRectF, point: QPointF) -> Point:
    width, height = page.geometry.display_size

    return Point(
        (point.x() - rect.x()) * width / rect.width(),
        height - (point.y() - rect.y()) * height / rect.height(),
    )


def _unit(frame: QTransform) -> float:
    """Yazı boyutunun ekrandaki uzunluğu."""
    return QLineF(QPointF(), QPointF(frame.m11(), frame.m12())).length()


def _framed(box: QRectF, unit: float) -> QRectF:
    x, y = _FRAME_X / unit, _FRAME_Y / unit

    return box.adjusted(-x, -y, x, y)


def _grown(box: QRectF, distance: float) -> QRectF:
    return box.adjusted(-distance, -distance, distance, distance)


def _handle(box: QRectF, unit: float) -> QRectF:
    width, height = _HANDLE.width() / unit, _HANDLE.height() / unit

    return QRectF(
        box.center().x() - width / 2, box.top() - height / 2, width, height
    )
