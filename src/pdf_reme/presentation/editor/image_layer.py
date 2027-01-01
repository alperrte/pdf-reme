"""Tuvalin görsel katmanı: görseli bulur, çerçevesini ve tutamaçlarını çizer,
fareyle verilen yeri hesaplar. Yerler sayfanın ekranda durduğu uzaydadır."""

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, auto

import qtawesome as qta
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QTransform,
)
from PySide6.QtWidgets import QApplication

from pdf_reme.application.editing.image_layout import (
    HANDLES,
    Handle,
    Snap,
    center_of,
    centered,
    crop_window,
    dragged,
    first_size,
    frame_of,
    in_space,
    moved,
    rotated,
    snap,
    snap_lines,
    spanned,
    upright,
    window_dragged,
    window_moved,
    with_crop_window,
)
from pdf_reme.application.editing.images import (
    ImageAction,
    ImagePlacement,
    PageImage,
)
from pdf_reme.application.editing.pages import (
    PageId,
    RenderSource,
    SessionPage,
)
from pdf_reme.application.editing.session import AnalyzedPage
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Box, Matrix, Point, Quad
from pdf_reme.presentation.editor.image_drafts import DraftMode, ImageDraft
from pdf_reme.presentation.editor.palette import (
    HOVERED,
    INK,
    MARK,
    PAPER,
    WARNING,
)

# Ekran uzunlukları.
_HANDLE_SIDE = 9
_HANDLE_REACH = 9
# Kenarı bundan kısa görünen çerçevenin ortasında tutamaç olmaz.
_MIDDLE_ROOM = 44
# Bundan küçük görünen görselin içi, taşımak için boş kalır.
_INNER_ROOM = 20
_TURN_DISTANCE = 24
_TURN_RADIUS = 9
_TURN_ICON = 11
_SNAP_REACH = 6
_BADGE_GAP = 16
# Görselin sayfada kalan en küçük parçası ve en kısa kenarı, punto.
_KEPT_SIDE = 12
_MIN_SIDE = 4
_RIGHT_ANGLE = 90
_TURN_STEP = 15
# Dik açının bu kadar yakınına gelince ona oturulur.
_TURN_REACH = 2
# Sayfayı kaplayan görsel, seçilmeden sürüklenemez.
_PAGE_SHARE = 0.9
_CARRIED_OPACITY = 0.6
_DIMMED = QColor(23, 32, 51, 150)
_HANDLE_CURSORS = (
    Qt.CursorShape.SizeHorCursor,
    Qt.CursorShape.SizeBDiagCursor,
    Qt.CursorShape.SizeVerCursor,
    Qt.CursorShape.SizeFDiagCursor,
)


class Part(Enum):
    """Görselin fareyle tutulan yeri."""

    INSIDE = auto()
    HANDLE = auto()
    TURN = auto()


@dataclass(frozen=True)
class Carried:
    """Sayfada yeri henüz seçilmemiş görsel."""

    width: int
    height: int
    ghost: QImage


@dataclass(frozen=True)
class PagePlace:
    """Sayfa ve görünümdeki yeri."""

    page: SessionPage
    rect: QRectF

    @property
    def scale(self) -> float:
        """Sayfa biriminin ekrandaki uzunluğu."""
        return self.rect.width() / self.size[0]

    @property
    def size(self) -> tuple[float, float]:
        return self.page.geometry.display_size

    @property
    def to_screen(self) -> QTransform:
        width, height = self.size

        return QTransform(
            self.rect.width() / width,
            0,
            0,
            -self.rect.height() / height,
            self.rect.x(),
            self.rect.bottom(),
        )

    def spot(self, point: QPointF) -> Point:
        mapped = self.to_screen.inverted()[0].map(point)

        return Point(mapped.x(), mapped.y())

    def map(self, point: Point) -> QPointF:
        return self.to_screen.map(QPointF(point.x, point.y))

    def shape(self, quad: Quad) -> QPolygonF:
        return QPolygonF([self.map(corner) for corner in quad.corners])


@dataclass
class _Drag:
    part: Part
    start: Point
    # Ekrandaki ilk nokta; el titremesi sürükleme sayılmaz.
    pressed: QPointF
    origin: ImagePlacement | None
    handle: Handle | None = None
    # Tutamacın ortasının imlece uzaklığı.
    offset: Point = field(default_factory=lambda: Point(0, 0))
    guides: tuple[Box, ...] = ()
    is_live: bool = False
    snap: Snap = field(default_factory=Snap)
    degrees: float = 0


class ImageLayer(QObject):
    # Sayfa kimliği ve görselin sırası.
    chosen = Signal(object, int)
    # Sürüklenen görselin yeri değişti.
    dragged = Signal()
    dropped = Signal()
    # Taşınan görselin yeri seçildi: sayfa kimliği ve yer.
    placed = Signal(object, object)

    def __init__(
        self,
        find: Callable[[SessionPage], AnalyzedPage | None],
        parent: QObject,
    ) -> None:
        super().__init__(parent)

        self._find = find
        self.draft: ImageDraft | None = None
        self.carried: Carried | None = None
        self.keeps_ratio = True
        self._drag: _Drag | None = None
        # Taşınan görselin sayfadaki geçici yeri.
        self._aimed: tuple[PageId, ImagePlacement] | None = None

    # ------------------------------------------------------------------
    # Bulma

    def image_at(
        self, place: PagePlace, point: QPointF, under: int | None = None
    ) -> int | None:
        """Noktadaki, verilmişse `under` görselinin arkasındaki en üstteki
        seçilebilir görselin sırası."""
        images = self._images(place.page)
        spot = place.spot(point)

        for index in reversed(range(len(images) if under is None else under)):
            image = images[index]

            if is_selectable(image) and _holds(
                _placed(place.page, image), spot
            ):
                return index

        return None

    def outline(self, place: PagePlace, index: int) -> QPolygonF:
        image = self._images(place.page)[index]

        return place.shape(_placed(place.page, image).outline)

    def _images(self, page: SessionPage) -> tuple[PageImage, ...]:
        found = self._find(page)

        return found.images if found else ()

    def part_at(self, place: PagePlace, point: QPointF) -> Part | None:
        """Seçili görselin bu noktadaki parçası."""
        return self._grip_at(place, point)[0]

    def _grip_at(
        self, place: PagePlace, point: QPointF
    ) -> tuple[Part | None, Handle | None]:
        draft = self.draft

        if draft is None or draft.page is not place.page:
            return None, None

        frame = self._frame(draft)

        if draft.allows(ImageAction.TRANSFORM):
            reach = _handle_reach(place, frame)

            for handle in _shown_handles(place, frame):
                if _near(place.map(frame.apply(handle.point)), point, reach):
                    return Part.HANDLE, handle

            if draft.mode is not DraftMode.CROP and _near(
                self._turn_grip(place, frame)[1], point, _TURN_RADIUS + 2
            ):
                return Part.TURN, None

        inside = _holds(draft.placement, place.spot(point))

        return (Part.INSIDE if inside else None), None

    def holds(self, place: PagePlace, point: QPointF) -> bool:
        """Nokta, çalışılan görselin üstünde mi? Kırparken gizlenen kısım da
        sayılır."""
        draft = self.draft

        return (
            draft is not None
            and draft.page is place.page
            and (
                self.part_at(place, point) is not None
                or draft.mode is DraftMode.CROP
                and _holds(
                    ImagePlacement(draft.placement.matrix), place.spot(point)
                )
            )
        )

    def cursor_at(
        self, place: PagePlace, point: QPointF
    ) -> QCursor | Qt.CursorShape | None:
        part, handle = self._grip_at(place, point)

        if part is Part.HANDLE:
            frame = self._frame(self.draft)
            away = place.map(frame.apply(handle.point)) - place.map(
                frame.apply(handle.opposite)
            )
            angle = math.degrees(math.atan2(-away.y(), away.x()))

            return _HANDLE_CURSORS[round(angle / 45) % 4]

        if part is Part.TURN:
            return QCursor(qta.icon("fa5s.sync-alt", color=INK).pixmap(18, 18))

        if part is Part.INSIDE and self.draft.allows(ImageAction.TRANSFORM):
            return Qt.CursorShape.SizeAllCursor

        return None

    @staticmethod
    def _frame(draft: ImageDraft) -> Matrix:
        """Tutamaçların durduğu çerçeve; kırparken kırpma alanınınki."""
        if draft.mode is not DraftMode.CROP:
            return frame_of(draft.placement)

        window = crop_window(draft.placement)

        return (
            Matrix(
                window.width, 0, 0, window.height, window.left, window.bottom
            )
            @ upright(draft.placement.matrix)[1]
        )

    # ------------------------------------------------------------------
    # Sürükleme

    @property
    def is_dragging(self) -> bool:
        return self._drag is not None

    def start(
        self, place: PagePlace, point: QPointF, *, is_new: bool = False
    ) -> bool:
        """Görselin tutulduğu yerden sürüklemeye hazırlanır. `is_new`, aynı
        basışla seçilen görseldir."""
        part, handle = self._grip_at(place, point)
        draft = self.draft

        if part is None or not draft.allows(ImageAction.TRANSFORM):
            return False

        if is_new and _fills(draft.placement, place.size):
            return False

        spot = place.spot(point)
        drag = _Drag(part, spot, point, draft.placement, handle)

        if handle is not None:
            grip = self._frame(draft).apply(handle.point)
            drag.offset = Point(grip.x - spot.x, grip.y - spot.y)

        drag.guides = self._guides(place)
        self._drag = drag

        return True

    def start_span(self, place: PagePlace, point: QPointF) -> None:
        """Taşınan görsel bırakılacağı yerde tutulur."""
        self._drag = _Drag(Part.INSIDE, place.spot(point), point, None)
        self.aim(place, point)

    def aim(self, place: PagePlace, point: QPointF) -> None:
        """Taşınan görsel imlecin altında gösterilir."""
        self._aimed = (
            place.page.id,
            first_placement(
                place.page,
                (self.carried.width, self.carried.height),
                place.spot(point),
            ),
        )

    def forget_aim(self) -> None:
        self._aimed = None

    def drag(
        self,
        place: PagePlace,
        point: QPointF,
        modifiers: Qt.KeyboardModifier,
    ) -> None:
        drag = self._drag

        if not drag.is_live:
            distance = (point - drag.pressed).manhattanLength()

            if distance < QApplication.startDragDistance():
                return

            drag.is_live = True

        spot = place.spot(point)
        is_shifted = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        is_free = bool(modifiers & Qt.KeyboardModifier.AltModifier)
        drag.snap = Snap()

        if drag.origin is None:
            ratio = self.carried.width / self.carried.height
            placement = spanned(
                drag.start, spot, None if is_shifted else ratio
            )

            if placement is not None:
                self._aimed = place.page.id, placement

            return

        if self.draft.mode is DraftMode.CROP:
            placement = _cropped(drag, spot)
        elif drag.part is Part.TURN:
            placement = _turned(drag, spot, is_shifted, is_free)
        elif drag.part is Part.HANDLE:
            placement = _resized(
                drag,
                spot,
                0 if is_free else _SNAP_REACH / place.scale,
                keeps_ratio=self.keeps_ratio is not is_shifted,
            )
        else:
            placement = _moved(
                drag,
                spot,
                0 if is_free else _SNAP_REACH / place.scale,
                place.size,
            )

        self.draft.placement = placement
        self.dragged.emit()

    def release(self) -> None:
        drag, self._drag = self._drag, None

        if drag.origin is None:
            page_id, placement = self._aimed
            self._aimed = None
            self.placed.emit(page_id, placement)
        elif drag.is_live:
            self.dropped.emit()

    def abort(self) -> bool:
        """Sürüklenen görsel yerine döner."""
        drag, self._drag = self._drag, None

        if drag is None:
            return False

        if drag.origin is not None and self.draft is not None:
            self.draft.placement = drag.origin
            self.dragged.emit()

        return True

    def _guides(self, place: PagePlace) -> tuple[Box, ...]:
        """Sayfanın, öbür görsellerin ve metin bloklarının kutuları."""
        found = self._find(place.page)
        width, height = place.size
        guides = [Box(0, 0, width, height)]

        if found:
            selection = self.draft.selection
            own = selection.index if selection else None
            guides += [
                _placed(place.page, image).outline.bounds
                for index, image in enumerate(found.images)
                if index != own and is_selectable(image)
            ]
            guides += [block.box for block in found.layout.blocks]

        return tuple(guides)

    # ------------------------------------------------------------------
    # Çizim

    def paint(
        self,
        painter: QPainter,
        place: PagePlace,
        shown: RenderSource | None,
    ) -> None:
        """`shown`, sayfanın çizilmiş olan görüntüsüdür."""
        draft = self.draft

        if self._aimed and self._aimed[0] == place.page.id:
            placement = self._aimed[1]
            painter.save()
            painter.setOpacity(_CARRIED_OPACITY)
            _paint_ghost(painter, place, self.carried.ghost, placement)
            painter.restore()
            painter.setPen(QPen(MARK, 1.3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolygon(place.shape(placement.outline))

        if draft is None or draft.page is not place.page:
            return

        if draft.paints_ghost(shown):
            self._paint_lifted(painter, place, draft, shown)

        self._paint_frame(painter, place, draft)

    def _paint_lifted(
        self,
        painter: QPainter,
        place: PagePlace,
        draft: ImageDraft,
        shown: RenderSource | None,
    ) -> None:
        painter.save()
        painter.setClipRect(place.rect)

        if draft.mode is DraftMode.CROP:
            whole = ImagePlacement(draft.placement.matrix)
            _paint_ghost(painter, place, draft.ghost, whole)
            painter.fillPath(
                _path(place, whole).subtracted(
                    _path(place, draft.placement)
                ),
                _DIMMED,
            )
        else:
            # Altında eski hali görünüyorsa ikisi ayırt edilmeli.
            is_over_old = (
                draft.original is not None and shown != draft.backdrop
            )
            painter.setOpacity(_CARRIED_OPACITY if is_over_old else 1)
            _paint_ghost(painter, place, draft.ghost, draft.placement)

        painter.restore()

    def _paint_frame(
        self, painter: QPainter, place: PagePlace, draft: ImageDraft
    ) -> None:
        edge = WARNING if draft.error is not None else MARK
        can_move = draft.allows(ImageAction.TRANSFORM)
        pen = QPen(edge, 1.3)

        if not can_move:
            pen.setStyle(Qt.PenStyle.DashLine)

        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolygon(place.shape(draft.placement.outline))
        drag = self._drag

        if drag is not None and drag.is_live:
            self._paint_guides(painter, place, drag)
            return

        if not can_move:
            return

        frame = self._frame(draft)

        if draft.mode is not DraftMode.CROP:
            self._paint_turn(painter, place, frame, edge)

        painter.setPen(QPen(edge, 1.3))
        painter.setBrush(PAPER)
        half = _HANDLE_SIDE / 2

        for handle in _shown_handles(place, frame):
            center = place.map(frame.apply(handle.point))
            painter.drawRoundedRect(
                QRectF(
                    center.x() - half,
                    center.y() - half,
                    _HANDLE_SIDE,
                    _HANDLE_SIDE,
                ),
                2,
                2,
            )

    def _paint_turn(
        self,
        painter: QPainter,
        place: PagePlace,
        frame: Matrix,
        edge: QColor,
    ) -> None:
        start, grip = self._turn_grip(place, frame)
        painter.drawLine(start, grip)
        painter.setBrush(PAPER)
        painter.drawEllipse(grip, _TURN_RADIUS, _TURN_RADIUS)
        half = _TURN_ICON / 2
        qta.icon("fa5s.sync-alt", color=edge.name()).paint(
            painter,
            QRectF(
                grip.x() - half, grip.y() - half, _TURN_ICON, _TURN_ICON
            ).toAlignedRect(),
        )

    @staticmethod
    def _turn_grip(
        place: PagePlace, frame: Matrix
    ) -> tuple[QPointF, QPointF]:
        """Döndürme tutamacının çerçevedeki ve dışındaki ucu; görünümün
        üstüne taşacaksa altta durur."""
        top = place.map(frame.apply(Point(0.5, 1)))
        bottom = place.map(frame.apply(Point(0.5, 0)))

        for start, back in ((top, bottom), (bottom, top)):
            away = start - back
            length = math.hypot(away.x(), away.y()) or 1
            grip = start + away * (_TURN_DISTANCE / length)

            if grip.y() > _TURN_RADIUS:
                break

        return start, grip

    def _paint_guides(
        self, painter: QPainter, place: PagePlace, drag: _Drag
    ) -> None:
        width, height = place.size
        painter.setPen(QPen(MARK, 1))

        if drag.snap.vertical is not None:
            painter.drawLine(
                place.map(Point(drag.snap.vertical, 0)),
                place.map(Point(drag.snap.vertical, height)),
            )

        if drag.snap.horizontal is not None:
            painter.drawLine(
                place.map(Point(0, drag.snap.horizontal)),
                place.map(Point(width, drag.snap.horizontal)),
            )

        if drag.part is Part.TURN:
            # Ekranda saat yönü artıdır.
            text = f"{round(-drag.degrees)}°"
            center = place.map(center_of(self.draft.placement))
            metrics = painter.fontMetrics()
            badge = QRectF(
                0,
                0,
                metrics.horizontalAdvance(text) + _BADGE_GAP,
                metrics.height() + _BADGE_GAP / 2,
            )
            badge.moveCenter(center)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(INK))
            painter.drawRoundedRect(badge, 5, 5)
            painter.setPen(PAPER)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)


def first_placement(
    page: SessionPage, size: tuple[int, int], center: Point
) -> ImagePlacement:
    """Boyutu verilmemiş yeni görselin yeri."""
    geometry = page.geometry

    return centered(
        first_size(*size, geometry.display_size, geometry.user_unit), center
    )


def is_selectable(image: PageImage) -> bool:
    """Gizli katmandaki veya alanı olmayan görsel tuvalde seçilemez."""
    matrix = image.placement.matrix

    return (
        EditabilityReason.HIDDEN_LAYER not in image.occurrence.reasons
        and abs(matrix.a * matrix.d - matrix.b * matrix.c) > 1e-6
    )


def _placed(page: SessionPage, image: PageImage) -> ImagePlacement:
    return in_space(image.placement, page.geometry.to_display)


def _holds(placement: ImagePlacement, spot: Point) -> bool:
    inner = frame_of(placement).inverse().apply(spot)

    return 0 <= inner.x <= 1 and 0 <= inner.y <= 1


def fills_page(image: PageImage, page: SessionPage) -> bool:
    return _fills(_placed(page, image), page.geometry.display_size)


def _fills(placement: ImagePlacement, page: tuple[float, float]) -> bool:
    width, height = page
    shown = placement.outline.bounds.intersection(Box(0, 0, width, height))

    return (
        shown is not None
        and shown.width * shown.height >= _PAGE_SHARE * width * height
    )


# ----------------------------------------------------------------------
# Sürüklenen yer


def _moved(
    drag: _Drag, spot: Point, reach: float, page: tuple[float, float]
) -> ImagePlacement:
    target = moved(
        drag.origin, spot.x - drag.start.x, spot.y - drag.start.y
    )
    drag.snap = snap(
        *snap_lines(target.outline.bounds), drag.guides, reach
    ) if reach else Snap()

    return kept_on_page(moved(target, drag.snap.x, drag.snap.y), page)


def kept_on_page(
    placement: ImagePlacement, page: tuple[float, float]
) -> ImagePlacement:
    """Görselin en azından bir parçası sayfada, tutulabilir kalır."""
    box = placement.outline.bounds
    x, y = (
        max(room - high, min(size - room - low, 0))
        for low, high, size, room in (
            (box.left, box.right, page[0], min(_KEPT_SIDE, box.width)),
            (box.bottom, box.top, page[1], min(_KEPT_SIDE, box.height)),
        )
    )

    return moved(placement, x, y) if x or y else placement


def _resized(
    drag: _Drag, spot: Point, reach: float, *, keeps_ratio: bool
) -> ImagePlacement:
    pointer = Point(spot.x + drag.offset.x, spot.y + drag.offset.y)
    handle = drag.handle
    frame = frame_of(drag.origin)
    is_straight = math.isclose(frame.b, 0, abs_tol=1e-6) and math.isclose(
        frame.c, 0, abs_tol=1e-6
    )

    # Oranı korunan köşe, imlecin tam altında durmaz.
    if reach and is_straight and not (keeps_ratio and handle.is_corner):
        drag.snap = snap(
            (pointer.x,) if handle.x != 0.5 else (),
            (pointer.y,) if handle.y != 0.5 else (),
            drag.guides,
            reach,
        )
        pointer = Point(pointer.x + drag.snap.x, pointer.y + drag.snap.y)

    return dragged(
        drag.origin,
        handle,
        pointer,
        keeps_ratio=keeps_ratio,
        min_side=_MIN_SIDE,
    )


def _turned(
    drag: _Drag, spot: Point, is_stepped: bool, is_free: bool
) -> ImagePlacement:
    center = center_of(drag.origin)
    frame = frame_of(drag.origin)
    start = math.degrees(math.atan2(frame.b, frame.a))
    degrees = math.degrees(
        math.atan2(spot.y - center.y, spot.x - center.x)
        - math.atan2(drag.start.y - center.y, drag.start.x - center.x)
    )
    step = _TURN_STEP if is_stepped else _RIGHT_ANGLE
    nearest = round((start + degrees) / step) * step - start

    if is_stepped or (
        not is_free and abs(nearest - degrees) <= _TURN_REACH
    ):
        degrees = nearest

    drag.degrees = (degrees + 180) % 360 - 180

    return rotated(drag.origin, degrees)


def _cropped(drag: _Drag, spot: Point) -> ImagePlacement:
    window = crop_window(drag.origin)
    inward = upright(drag.origin.matrix)[1].inverse()

    if drag.part is Part.HANDLE:
        target = inward.apply(
            Point(spot.x + drag.offset.x, spot.y + drag.offset.y)
        )

        return with_crop_window(
            drag.origin, window_dragged(window, drag.handle, target)
        )

    start, end = inward.apply(drag.start), inward.apply(spot)

    return with_crop_window(
        drag.origin, window_moved(window, end.x - start.x, end.y - start.y)
    )


# ----------------------------------------------------------------------
# Ekran


def _shown_sides(place: PagePlace, frame: Matrix) -> tuple[float, float]:
    return (
        math.hypot(frame.a, frame.b) * place.scale,
        math.hypot(frame.c, frame.d) * place.scale,
    )


def _shown_handles(place: PagePlace, frame: Matrix) -> list[Handle]:
    width, height = _shown_sides(place, frame)

    return [
        handle
        for handle in HANDLES
        if handle.is_corner
        or (handle.x == 0.5 and width >= _MIDDLE_ROOM)
        or (handle.y == 0.5 and height >= _MIDDLE_ROOM)
    ]


def _handle_reach(place: PagePlace, frame: Matrix) -> float:
    """Küçük görselin tutamaçları, içini tamamen kaplamaz."""
    room = min(_shown_sides(place, frame))

    return _HANDLE_REACH if room >= _INNER_ROOM * 2 else max(3.0, room / 4)


def _near(first: QPointF, second: QPointF, reach: float) -> bool:
    away = first - second

    return max(abs(away.x()), abs(away.y())) <= reach


def _path(place: PagePlace, placement: ImagePlacement) -> QPainterPath:
    path = QPainterPath()
    path.addPolygon(place.shape(placement.outline))
    path.closeSubpath()

    return path


def _paint_ghost(
    painter: QPainter,
    place: PagePlace,
    ghost: QImage | None,
    placement: ImagePlacement,
) -> None:
    if ghost is None:
        # Verisi okunamayan görselin yalnızca yeri gösterilir.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(HOVERED)
        painter.drawPolygon(place.shape(placement.outline))
        return

    painter.save()
    painter.setClipPath(
        _path(place, placement), Qt.ClipOperation.IntersectClip
    )
    matrix = placement.matrix
    painter.setTransform(
        QTransform(1 / ghost.width(), 0, 0, -1 / ghost.height(), 0, 1)
        * QTransform(
            matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f
        )
        * place.to_screen,
        True,
    )
    painter.drawImage(0, 0, ghost)
    painter.restore()
