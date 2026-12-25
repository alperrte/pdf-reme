"""Sayfanın öncesi/sonrası görüntüsünü tek tuvalde karşılaştıran bileşen."""

from enum import Enum

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from pdf_reme.application.enhancement.result import PreviewImage
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.widgets.focus_ring import DRAWS_OWN_FOCUS

MIN_ZOOM = 1.0
MAX_ZOOM = 8.0
ZOOM_STEP = 1.25

# Küçültülmüş kopyalar bu kenar uzunluğuna kadar üretilir.
_MIN_LEVEL_SIDE = 256
_MARGIN = 10
_DIVIDER_GRAB = 12
_HANDLE_RADIUS = 14
_SPLIT_STEP = 0.02
_SPLIT_BIG_STEP = 0.1
_PAN_STEP = 60.0
_WHEEL_NOTCH = 120
_LABEL_PADDING = 8


class ViewMode(str, Enum):
    COMPARE = "compare"
    BEFORE = "before"
    AFTER = "after"


def build_pyramid(image: PreviewImage) -> tuple[QImage, ...]:
    """Tam boy görüntü ve yarılanmış kopyaları. Tek adımda büyük küçültme
    titreştiği için çizimde hedefe en yakın boy kullanılır. Arayüz iş
    parçacığı dışında da çağrılabilir."""
    level = QImage(
        image.data,
        image.width,
        image.height,
        image.width * 3,
        QImage.Format.Format_RGB888,
    ).copy()
    levels = [level]

    while max(level.width(), level.height()) > _MIN_LEVEL_SIDE:
        level = level.scaled(
            max(1, level.width() // 2),
            max(1, level.height() // 2),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        levels.append(level)

    return tuple(levels)


def _fitted(size: QSizeF, bounds: QRectF) -> QRectF:
    """`size` oranını koruyarak `bounds` içine ortalanmış dikdörtgen."""
    scaled = size.scaled(bounds.size(), Qt.AspectRatioMode.KeepAspectRatio)
    rect = QRectF(QPointF(), scaled)
    rect.moveCenter(bounds.center())

    return rect


class BeforeAfterView(QWidget):
    zoom_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._theme_manager = get_theme_manager()
        self._before: tuple[QImage, ...] = ()
        self._after: tuple[QImage, ...] = ()
        self._mode = ViewMode.COMPARE
        self._zoom = MIN_ZOOM
        # Görünümün ortasına gelen sayfa noktası (0-1).
        self._center = QPointF(0.5, 0.5)
        # Karşılaştırma çizgisinin tuval genişliğine oranı.
        self._split = 0.5
        self._drag_split = False
        self._pan_from: QPointF | None = None
        self._labels = ("", "")
        self._message = ""

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setProperty(DRAWS_OWN_FOCUS, True)
        self.setMinimumSize(220, 220)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

    # ------------------------------------------------------------------
    # Durum
    # ------------------------------------------------------------------

    @property
    def zoom(self) -> float:
        return self._zoom

    @property
    def split(self) -> float:
        return self._split

    @property
    def has_images(self) -> bool:
        return bool(self._before)

    def set_images(
        self,
        before: tuple[QImage, ...],
        after: tuple[QImage, ...],
    ) -> None:
        """Yakınlaştırma ve konum korunur."""
        self._before = before
        self._after = after
        self._message = ""
        self._clamp_center()
        self.update()

    def clear(self, message: str = "") -> None:
        self._before = self._after = ()
        self._message = message
        self.fit()

    def set_message(self, message: str) -> None:
        self._message = message
        self.update()

    def set_mode(self, mode: ViewMode) -> None:
        self._mode = mode
        self.update()

    def set_labels(self, before: str, after: str) -> None:
        self._labels = (before, after)
        self.update()

    # ------------------------------------------------------------------
    # Yakınlaştırma ve kaydırma
    # ------------------------------------------------------------------

    def fit(self) -> None:
        self._center = QPointF(0.5, 0.5)
        self._set_zoom(MIN_ZOOM)

    def zoom_by(self, factor: float, anchor: QPointF | None = None) -> None:
        """`anchor` altındaki sayfa noktası yerinde kalır."""
        if not self._before:
            return

        view = self._viewport()
        anchor = anchor or view.center()
        page = self._page_rect()
        u = (anchor.x() - page.left()) / page.width()
        v = (anchor.y() - page.top()) / page.height()

        self._zoom = max(MIN_ZOOM, min(MAX_ZOOM, self._zoom * factor))
        page = self._page_rect()
        self._center = QPointF(
            (view.center().x() - anchor.x() + u * page.width())
            / page.width(),
            (view.center().y() - anchor.y() + v * page.height())
            / page.height(),
        )
        self._set_zoom(self._zoom)

    def pan_by(self, dx: float, dy: float) -> None:
        """İçeriği piksel olarak kaydırır."""
        if not self._before:
            return

        page = self._page_rect()
        self._center -= QPointF(dx / page.width(), dy / page.height())
        self._clamp_center()
        self.update()

    def _set_zoom(self, zoom: float) -> None:
        self._zoom = zoom
        self._clamp_center()
        self._update_cursor()
        self.zoom_changed.emit(zoom)
        self.update()

    def _clamp_center(self) -> None:
        if not self._before:
            return

        view = self._viewport()
        page = self._page_rect()

        def clamp(value: float, shown: float, total: float) -> float:
            if total <= shown:
                return 0.5

            half = shown / 2 / total

            return max(half, min(1 - half, value))

        self._center = QPointF(
            clamp(self._center.x(), view.width(), page.width()),
            clamp(self._center.y(), view.height(), page.height()),
        )

    # ------------------------------------------------------------------
    # Geometri
    # ------------------------------------------------------------------

    def _viewport(self) -> QRectF:
        return QRectF(self.rect()).adjusted(
            _MARGIN, _MARGIN, -_MARGIN, -_MARGIN
        )

    def _page_rect(self) -> QRectF:
        """Öncesi görüntüsünün (orijinal sayfa) ekrandaki alanı."""
        view = self._viewport()
        fitted = _fitted(QSizeF(self._before[0].size()), view)
        size = fitted.size() * self._zoom

        return QRectF(
            view.center().x() - self._center.x() * size.width(),
            view.center().y() - self._center.y() * size.height(),
            size.width(),
            size.height(),
        )

    def _divider_x(self) -> float:
        page = self._page_rect()
        low = max(page.left(), 0.0)
        high = min(page.right(), float(self.width()))

        return max(low, min(high, self._split * self.width()))

    def _set_divider(self, x: float) -> None:
        self._split = x / max(1, self.width())
        self._split = self._divider_x() / max(1, self.width())
        self.update()

    # ------------------------------------------------------------------
    # Çizim
    # ------------------------------------------------------------------

    def paintEvent(self, event) -> None:
        tokens = self._theme_manager.tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        frame = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(QPen(QColor(str(tokens["border"])), 1))
        painter.setBrush(QColor(str(tokens["content_bg"])))
        painter.drawRoundedRect(frame, 10, 10)
        painter.setClipRect(frame)

        if self._before:
            self._paint_pages(painter)
        elif self._message:
            painter.setPen(QColor(str(tokens["muted_text"])))
            painter.drawText(
                frame.adjusted(24, 24, -24, -24),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self._message,
            )

        if self.hasFocus():
            painter.setClipping(False)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(str(tokens["accent_primary"])), 2))
            painter.drawRoundedRect(frame, 10, 10)

        painter.end()

    def _paint_pages(self, painter: QPainter) -> None:
        page = self._page_rect()
        width, height = float(self.width()), float(self.height())
        before_label, after_label = self._labels

        if self._mode == ViewMode.COMPARE:
            x = self._divider_x()
            left = QRectF(0, 0, x, height)
            right = QRectF(x, 0, width - x, height)
        else:
            x = None
            left = right = QRectF(0, 0, width, height)

        if self._mode != ViewMode.AFTER:
            self._paint_side(painter, self._before, page, left)
            self._paint_label(painter, before_label, left, leading=True)

        if self._mode != ViewMode.BEFORE:
            target = _fitted(QSizeF(self._after[0].size()), page)
            self._paint_side(painter, self._after, target, right)
            self._paint_label(painter, after_label, right, leading=False)

        if x is not None:
            self._paint_divider(painter, x)

    def _paint_side(
        self,
        painter: QPainter,
        levels: tuple[QImage, ...],
        target: QRectF,
        clip: QRectF,
    ) -> None:
        needed = target.width() * self.devicePixelRatioF()
        image = next(
            (level for level in reversed(levels) if level.width() >= needed),
            levels[0],
        )

        painter.save()
        painter.setClipRect(clip, Qt.ClipOperation.IntersectClip)
        painter.drawImage(target, image)
        painter.restore()

    def _paint_label(
        self,
        painter: QPainter,
        text: str,
        side: QRectF,
        *,
        leading: bool,
    ) -> None:
        if not text:
            return

        metrics = painter.fontMetrics()
        box = QRectF(
            0,
            _MARGIN,
            metrics.horizontalAdvance(text) + 2 * _LABEL_PADDING,
            metrics.height() + _LABEL_PADDING,
        )

        if leading:
            box.moveLeft(_MARGIN)
        else:
            box.moveRight(self.width() - _MARGIN)

        painter.save()
        painter.setClipRect(side, Qt.ClipOperation.IntersectClip)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(15, 20, 32, 190))
        painter.drawRoundedRect(box, 6, 6)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def _paint_divider(self, painter: QPainter, x: float) -> None:
        accent = QColor(str(self._theme_manager.tokens()["accent_primary"]))
        middle = self.height() / 2

        painter.setPen(QPen(accent, 2))
        painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        painter.setBrush(accent)
        painter.setPen(QPen(QColor("#FFFFFF"), 2))
        painter.drawEllipse(
            QPointF(x, middle), _HANDLE_RADIUS, _HANDLE_RADIUS
        )

        # Sürüklenebilirliği anlatan iki ok ucu.
        for direction in (-1, 1):
            tip = x + direction * 8
            back = x + direction * 4
            painter.drawPolyline(
                [
                    QPointF(back, middle - 4),
                    QPointF(tip, middle),
                    QPointF(back, middle + 4),
                ]
            )

    # ------------------------------------------------------------------
    # Girdi
    # ------------------------------------------------------------------

    def _near_divider(self, position: QPointF) -> bool:
        return (
            self._mode == ViewMode.COMPARE
            and abs(position.x() - self._divider_x()) <= _DIVIDER_GRAB
        )

    def _update_cursor(self, position: QPointF | None = None) -> None:
        shape = Qt.CursorShape.ArrowCursor

        if self._before:
            if self._drag_split or (
                position is not None and self._near_divider(position)
            ):
                shape = Qt.CursorShape.SizeHorCursor
            elif self._pan_from is not None:
                shape = Qt.CursorShape.ClosedHandCursor
            elif self._zoom > MIN_ZOOM:
                shape = Qt.CursorShape.OpenHandCursor

        self.setCursor(shape)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._before:
            super().mousePressEvent(event)
            return

        position = event.position()

        if self._near_divider(position):
            self._drag_split = True
        elif self._zoom > MIN_ZOOM:
            self._pan_from = position
        elif self._mode == ViewMode.COMPARE:
            self._drag_split = True
            self._set_divider(position.x())

        self._update_cursor(position)

    def mouseMoveEvent(self, event) -> None:
        position = event.position()

        if not self._before:
            return

        if self._drag_split:
            self._set_divider(position.x())
        elif self._pan_from is not None:
            delta = position - self._pan_from
            self._pan_from = position
            self.pan_by(delta.x(), delta.y())

        self._update_cursor(position)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_split = False
        self._pan_from = None
        self._update_cursor(event.position())

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta()

        if not self._before:
            event.ignore()
        elif event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            notches = delta.y() / _WHEEL_NOTCH
            self.zoom_by(ZOOM_STEP**notches, event.position())
            event.accept()
        elif self._zoom > MIN_ZOOM:
            dx, dy = delta.x(), delta.y()

            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                dx, dy = dy, dx

            scale = _PAN_STEP / _WHEEL_NOTCH
            self.pan_by(dx * scale, dy * scale)
            event.accept()
        else:
            # Sığdırılmışken tekerlek sayfayı kaydırır.
            event.ignore()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        modifiers = event.modifiers()
        horizontal = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(key, 0)
        vertical = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(key, 0)

        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_by(ZOOM_STEP)
        elif key == Qt.Key.Key_Minus:
            self.zoom_by(1 / ZOOM_STEP)
        elif key == Qt.Key.Key_0:
            self.fit()
        elif (
            horizontal
            and self._before
            and self._mode == ViewMode.COMPARE
            and not modifiers & Qt.KeyboardModifier.ControlModifier
        ):
            step = (
                _SPLIT_BIG_STEP
                if modifiers & Qt.KeyboardModifier.ShiftModifier
                else _SPLIT_STEP
            )
            self._set_divider(
                self._divider_x() + horizontal * step * self.width()
            )
        elif (horizontal or vertical) and self._zoom > MIN_ZOOM:
            self.pan_by(-horizontal * _PAN_STEP, -vertical * _PAN_STEP)
        else:
            super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._clamp_center()

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.update()
