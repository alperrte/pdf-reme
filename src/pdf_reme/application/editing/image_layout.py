"""Görselin sayfadaki yerini hesaplayan saf geometri.

Bütün yerler sayfanın ekranda durduğu uzaydadır (`PageGeometry.to_display`):
x sağa, y yukarı artar. Kullanıcı uzayına `in_space` ile geçilir.

Görünen kısım dik bir çerçeveyle anlatılır: kendi sağı ekranın sağına en yakın,
aynalanmamış birim kare. Panelin genişliği, tutamaçlar ve aynalama bu çerçeveye
göredir; görsel sayfada hangi yönde saklanmış olursa olsun kullanıcının
gördüğüyle aynı davranırlar."""

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum, auto

from pdf_reme.application.editing.images import (
    MIN_IMAGE_SIDE,
    UNIT_SQUARE,
    ImagePlacement,
)
from pdf_reme.domain.document.geometry import Box, Matrix, Point

# Birim kareyi kendi üstüne getiren sekiz dönüşüm.
_TURNS = tuple(
    Matrix.translation(-0.5, -0.5)
    @ flip
    @ Matrix(cos, sin, -sin, cos, 0, 0)
    @ Matrix.translation(0.5, 0.5)
    for flip in (Matrix.identity(), Matrix.scaling(-1, 1))
    for cos, sin in ((1, 0), (0, 1), (-1, 0), (0, -1))
)
_CENTER = Point(0.5, 0.5)
# Yeni görsel sayfanın bu kadarından büyük konmaz.
_PAGE_SHARE = 0.6
# Çözünürlüğü bilinmeyen görselin pikseli 1/96 inç sayılır.
_POINTS_PER_PIXEL = 72 / 96
_POINTS_PER_INCH = 72
# Kırpma çerçevesinin en küçük kenarı, görselin oranı olarak.
_MIN_CROP = 0.02


class FitMode(Enum):
    """Yeni görselin eskisinin alanına yerleşmesi."""

    # Oranı korunur, tamamı görünür.
    FIT = auto()
    # Oranı korunur, alanı doldurur; taşan kısmı kırpılır.
    FILL = auto()
    # Eski alanın ölçülerini alır.
    STRETCH = auto()
    FREE = auto()


class Alignment(Enum):
    LEFT = auto()
    CENTER = auto()
    RIGHT = auto()
    TOP = auto()
    MIDDLE = auto()
    BOTTOM = auto()


@dataclass(frozen=True, slots=True)
class Handle:
    """Çerçevenin köşesi veya kenar ortası; birim karedeki yeri."""

    x: float
    y: float

    @property
    def is_corner(self) -> bool:
        return 0.5 not in (self.x, self.y)

    @property
    def point(self) -> Point:
        return Point(self.x, self.y)

    @property
    def opposite(self) -> Point:
        return Point(1 - self.x, 1 - self.y)


HANDLES = tuple(
    Handle(x, y)
    for x in (0, 0.5, 1)
    for y in (0, 0.5, 1)
    if (x, y) != (0.5, 0.5)
)


@dataclass(frozen=True, slots=True)
class Snap:
    """Yakındaki çizgilere oturmak için gereken kaydırma."""

    x: float = 0
    y: float = 0
    # Oturulan dikey ve yatay kılavuzların yeri.
    vertical: float | None = None
    horizontal: float | None = None


# ----------------------------------------------------------------------
# Çerçeve


def in_space(placement: ImagePlacement, matrix: Matrix) -> ImagePlacement:
    """Aynı yerin, `matrix` ile geçilen uzaydaki karşılığı."""
    return ImagePlacement(placement.matrix @ matrix, placement.crop)


def upright(frame: Matrix) -> tuple[Matrix, Matrix]:
    """`frame`, `dönüş @ dik çerçeve` olarak ayrılır."""
    turn = max(_TURNS, key=lambda one: _uprightness(one @ frame))

    return turn.inverse(), turn @ frame


def _uprightness(frame: Matrix) -> float:
    if frame.a * frame.d - frame.b * frame.c < 0:
        return -math.inf

    return frame.a / math.hypot(frame.a, frame.b) + frame.d / math.hypot(
        frame.c, frame.d
    )


def frame_of(placement: ImagePlacement) -> Matrix:
    """Görünen kısmın dik çerçevesi."""
    return upright(_crop_matrix(placement.crop) @ placement.matrix)[1]


def with_frame(placement: ImagePlacement, frame: Matrix) -> ImagePlacement:
    """Dik çerçevesi `frame` olan yer; görselin yönü ve kırpması korunur."""
    return ImagePlacement(
        placement.matrix @ frame_of(placement).inverse() @ frame,
        placement.crop,
    )


def _crop_matrix(crop: Box | None) -> Matrix:
    box = crop or UNIT_SQUARE

    return Matrix(box.width, 0, 0, box.height, box.left, box.bottom)


def sides(frame: Matrix) -> tuple[float, float]:
    """Çerçevenin eni ve boyu."""
    return math.hypot(frame.a, frame.b), math.hypot(frame.c, frame.d)


def center_of(placement: ImagePlacement) -> Point:
    return frame_of(placement).apply(_CENTER)


# ----------------------------------------------------------------------
# Taşıma, döndürme, boyutlandırma


def moved(placement: ImagePlacement, x: float, y: float) -> ImagePlacement:
    return in_space(placement, Matrix.translation(x, y))


def rotated(placement: ImagePlacement, degrees: float) -> ImagePlacement:
    """Görünen kısmın ortası çevresinde, saat yönünün tersine."""
    center = center_of(placement)

    return in_space(
        placement,
        Matrix.translation(-center.x, -center.y)
        @ Matrix.rotation(degrees)
        @ Matrix.translation(center.x, center.y),
    )


def turned(placement: ImagePlacement, quarters: int) -> ImagePlacement:
    """Çeyrek dönüş; `Matrix.rotation` gibi yuvarlama hatası bırakmaz."""
    center = center_of(placement)
    turn = _TURNS[quarters % 4]

    return in_space(
        placement,
        Matrix.translation(-center.x, -center.y)
        @ Matrix(turn.a, turn.b, turn.c, turn.d, 0, 0)
        @ Matrix.translation(center.x, center.y),
    )


def flipped(
    placement: ImagePlacement, *, is_horizontal: bool
) -> ImagePlacement:
    mirror = (
        Matrix(-1, 0, 0, 1, 1, 0)
        if is_horizontal
        else Matrix(1, 0, 0, -1, 0, 1)
    )
    frame = frame_of(placement)

    return in_space(placement, frame.inverse() @ mirror @ frame)


def dragged(
    placement: ImagePlacement,
    handle: Handle,
    pointer: Point,
    *,
    keeps_ratio: bool,
    min_side: float = MIN_IMAGE_SIDE,
) -> ImagePlacement:
    """Tutamaç `pointer` noktasına çekilir, karşısı yerinde kalır. Görsel
    ters dönmez ve `min_side` uzunluğundan kısalmaz."""
    frame = frame_of(placement)
    spot = frame.inverse().apply(pointer)
    fixed = handle.opposite
    width, height = sides(frame)
    x = _stretch(spot.x, fixed.x, handle.x)
    y = _stretch(spot.y, fixed.y, handle.y)
    least_x, least_y = (
        min(1, min_side / side) for side in (width, height)
    )

    if keeps_ratio and handle.is_corner:
        # İmleç köşegenden ayrılınca çerçeve ona en yakın noktada durur.
        share = width**2 / (width**2 + height**2)
        x = y = max(least_x, least_y, x * share + y * (1 - share))

    return _scaled(placement, max(least_x, x), max(least_y, y), fixed)


def _stretch(spot: float, fixed: float, handle: float) -> float:
    return 1 if handle == 0.5 else (spot - fixed) / (handle - fixed)


def _scaled(
    placement: ImagePlacement, x: float, y: float, fixed: Point
) -> ImagePlacement:
    """`fixed`, dik çerçevenin yerinde kalan noktasıdır."""
    return with_frame(
        placement,
        Matrix.translation(-fixed.x, -fixed.y)
        @ Matrix.scaling(x, y)
        @ Matrix.translation(fixed.x, fixed.y)
        @ frame_of(placement),
    )


def with_size(
    placement: ImagePlacement, width: float, height: float
) -> ImagePlacement:
    """Sol üst köşesi yerinde kalır."""
    old_width, old_height = sides(frame_of(placement))

    return _scaled(
        placement, width / old_width, height / old_height, Point(0, 1)
    )


# ----------------------------------------------------------------------
# Yeni görselin yeri


def first_size(
    width: int, height: int, page: tuple[float, float], user_unit: float
) -> tuple[float, float]:
    """Yeni eklenen görselin, sayfaya göre uygun başlangıç boyutu."""
    scale = _POINTS_PER_PIXEL / user_unit
    scale = min(
        scale,
        page[0] * _PAGE_SHARE / width,
        page[1] * _PAGE_SHARE / height,
    )

    return width * scale, height * scale


def centered(size: tuple[float, float], center: Point) -> ImagePlacement:
    width, height = size

    return ImagePlacement(
        Matrix(
            width, 0, 0, height, center.x - width / 2, center.y - height / 2
        )
    )


def spanned(
    start: Point, end: Point, ratio: float | None
) -> ImagePlacement | None:
    """Sürüklenen köşegendeki görsel; `ratio` (en / boy) verilirse korunur.
    Alan henüz oluşmadıysa None."""
    width, height = abs(end.x - start.x), abs(end.y - start.y)

    if ratio is not None:
        width = max(width, height * ratio)
        height = width / ratio

    if min(width, height) < MIN_IMAGE_SIDE:
        return None

    return ImagePlacement(
        Matrix(
            width,
            0,
            0,
            height,
            start.x if end.x >= start.x else start.x - width,
            start.y if end.y >= start.y else start.y - height,
        )
    )


def replaced(
    area: ImagePlacement, size: tuple[int, int], mode: FitMode
) -> ImagePlacement:
    """`size` boyutundaki görselin, `area` ile görünen alandaki yeri. Eski
    görselin kırpması ve aynası yenisine geçmez."""
    frame = frame_of(area)
    width, height = sides(frame)
    # Birden büyükse yeni görsel alandan daha geniştir.
    excess = (size[0] / size[1]) / (width / height)
    crop = None

    if mode is FitMode.STRETCH:
        x = y = 1.0
    elif mode is FitMode.FILL:
        x, y = max(1.0, excess), max(1.0, 1 / excess)

        if not math.isclose(excess, 1):
            crop = Box(
                (1 - 1 / x) / 2,
                (1 - 1 / y) / 2,
                (1 + 1 / x) / 2,
                (1 + 1 / y) / 2,
            )
    else:
        x, y = min(1.0, excess), min(1.0, 1 / excess)

    return ImagePlacement(
        Matrix(x, 0, 0, y, (1 - x) / 2, (1 - y) / 2) @ frame, crop
    )


def free_shift(
    box: Box, page: Box, obstacles: Iterable[Box], gap: float
) -> Point | None:
    """Kopyanın, hiçbir şeyin üstüne gelmeden konabileceği en yakın yer."""
    obstacles = [*obstacles, box]
    x, y = box.width + gap, box.height + gap

    for shift in (Point(x, 0), Point(0, -y), Point(-x, 0), Point(0, y)):
        target = _shifted(box, shift.x, shift.y)

        if page.contains(target) and not any(
            _overlaps(target, obstacle) for obstacle in obstacles
        ):
            return shift

    return None


def _shifted(box: Box, x: float, y: float) -> Box:
    return Box(box.left + x, box.bottom + y, box.right + x, box.top + y)


def _overlaps(first: Box, second: Box) -> bool:
    shared = first.intersection(second)

    return shared is not None and shared.width > 0 and shared.height > 0


# ----------------------------------------------------------------------
# Kırpma


def crop_window(placement: ImagePlacement) -> Box:
    """Kırpma alanının, görselin tamamının dik çerçevesindeki yeri."""
    turn, _ = upright(placement.matrix)

    return (placement.crop or UNIT_SQUARE).transformed(turn).bounds


def with_crop_window(
    placement: ImagePlacement, window: Box
) -> ImagePlacement:
    """Görselin tamamını gösteren alan kırpma sayılmaz."""
    turn, _ = upright(placement.matrix)
    crop = window.transformed(turn.inverse()).bounds

    return ImagePlacement(
        placement.matrix, None if crop.contains(UNIT_SQUARE) else crop
    )


def window_dragged(window: Box, handle: Handle, spot: Point) -> Box:
    """Kırpma alanının tutamacı, görselin içinde kalarak çekilir."""
    x, y = _clamped(spot.x, 0, 1), _clamped(spot.y, 0, 1)
    left, right = window.left, window.right
    bottom, top = window.bottom, window.top

    if handle.x == 0:
        left = min(x, right - _MIN_CROP)
    elif handle.x == 1:
        right = max(x, left + _MIN_CROP)

    if handle.y == 0:
        bottom = min(y, top - _MIN_CROP)
    elif handle.y == 1:
        top = max(y, bottom + _MIN_CROP)

    return Box(left, bottom, right, top)


def window_moved(window: Box, x: float, y: float) -> Box:
    return _shifted(
        window,
        _clamped(x, -window.left, 1 - window.right),
        _clamped(y, -window.bottom, 1 - window.top),
    )


def _clamped(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


# ----------------------------------------------------------------------
# Hizalama ve kılavuzlar


def aligned(
    placement: ImagePlacement, alignment: Alignment, page: tuple[float, float]
) -> ImagePlacement:
    """Görünen kısım sayfanın kenarına veya ortasına gelir."""
    box = placement.outline.bounds
    width, height = page
    x, y = {
        Alignment.LEFT: (-box.left, 0),
        Alignment.CENTER: ((width - box.width) / 2 - box.left, 0),
        Alignment.RIGHT: (width - box.right, 0),
        Alignment.TOP: (0, height - box.top),
        Alignment.MIDDLE: (0, (height - box.height) / 2 - box.bottom),
        Alignment.BOTTOM: (0, -box.bottom),
    }[alignment]

    return moved(placement, x, y)


def snap(
    xs: Sequence[float],
    ys: Sequence[float],
    guides: Iterable[Box],
    reach: float,
) -> Snap:
    """`xs` ve `ys`, taşınan görselin hizalanabilecek yerleridir; kutuların
    kenarları ve ortaları kılavuzdur. `reach` uzaklığındaki en yakını seçilir.
    """
    guides = list(guides)
    x, vertical = _nearest(
        xs,
        [
            line
            for box in guides
            for line in (box.left, (box.left + box.right) / 2, box.right)
        ],
        reach,
    )
    y, horizontal = _nearest(
        ys,
        [
            line
            for box in guides
            for line in (box.bottom, (box.bottom + box.top) / 2, box.top)
        ],
        reach,
    )

    return Snap(x, y, vertical, horizontal)


def snap_lines(box: Box) -> tuple[tuple[float, ...], tuple[float, ...]]:
    return (
        (box.left, (box.left + box.right) / 2, box.right),
        (box.bottom, (box.bottom + box.top) / 2, box.top),
    )


def _nearest(
    places: Sequence[float], lines: Sequence[float], reach: float
) -> tuple[float, float | None]:
    found = min(
        ((line - place, line) for place in places for line in lines),
        key=lambda one: abs(one[0]),
        default=(0.0, None),
    )

    return found if abs(found[0]) <= reach else (0.0, None)


def resolution(
    size: tuple[int, int], placement: ImagePlacement, user_unit: float
) -> int:
    """Görselin sayfadaki çözünürlüğü, inç başına piksel; en düşük yönde."""
    lengths = sides(placement.matrix)

    return round(
        min(
            pixels * _POINTS_PER_INCH / (length * user_unit)
            for pixels, length in zip(size, lengths, strict=True)
        )
    )
