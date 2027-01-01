"""Harflerin ekran uzayındaki yeri, görünürlüğü ve üst üste çizilenleri."""

import math
from array import array
from collections.abc import Callable, Iterable
from typing import NamedTuple

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.text import Glyph, TextRenderingMode, Unresolved

# Ekran birimi. Bundan büyük koordinat hiçbir gerçek sayfada yoktur ve
# hesaplarda taşmaya yol açar.
_COORDINATE_LIMIT = 1e7
# Ekran birimi. Daha küçük yazı görünmez ve ölçülemez.
_MIN_SIZE = 0.01
# Yazı boyutuna oranı: aynı harfin bu kadar yakındaki kopyası gölge veya
# sahte kalındır. En dar harfin ilerlemesinden küçük olmalıdır.
_OVERPRINT_DRIFT = 0.12
# Yükseklik ve ilerleme bilinmiyorsa harf yarım yazı boyu genişlikte sayılır.
_ADVANCE_TO_SIZE = 2.0
# Bu kadar harfte bir iptal isteğine bakılır.
_CANCEL_CHECK_INTERVAL = 1000
_UNSEEN_MODES = (TextRenderingMode.INVISIBLE, TextRenderingMode.CLIP)


class PlacedGlyph(NamedTuple):
    glyph: Glyph
    # Çizim sırası; büyük olan üsttedir.
    order: int
    # Taban çizgisindeki başlangıç.
    x: float
    y: float
    # Dörtgenin sol alt köşesi, alt kenarı ve sol kenarı.
    left_x: float
    left_y: float
    base_x: float
    base_y: float
    up_x: float
    up_y: float
    advance_x: float
    advance_y: float
    # Yazının yönü, derece.
    angle: float
    # Taban çizgisine dik yükseklik. Model ekrandaki punto boyunu taşımaz;
    # font yüksekliği ona en yakın ölçüdür.
    size: float
    is_space: bool


class PlacedGlyphs:
    """Yerleşmiş harfler, sayıları tek dizide: 200.000 harf ayrı nesneler
    olarak 100 MiB'den fazla tutar."""

    _WIDTH = len(PlacedGlyph._fields) - 1

    def __init__(self, items: Iterable[PlacedGlyph]) -> None:
        self._glyphs: list[Glyph] = []
        self._values = array("d")

        for item in items:
            self._glyphs.append(item.glyph)
            self._values.extend(item[1:])

    def __len__(self) -> int:
        return len(self._glyphs)

    def __getitem__(self, number: int) -> PlacedGlyph:
        at = number * self._WIDTH
        order, *values, is_space = self._values[at : at + self._WIDTH]

        return PlacedGlyph(
            self._glyphs[number], int(order), *values, bool(is_space)
        )


def place_glyphs(
    content: PageContent, check_cancelled: Callable[[], None]
) -> tuple[list[PlacedGlyph], list[PlacedGlyph], list[Glyph]]:
    """Görünen harfler, görünmez yazılanlar ve ekranda olmayanların tamamı;
    üçü de çizim sırasında. Görünmez yazı, taranmış sayfanın metnidir."""
    matrix = content.geometry.to_display
    width, height = content.geometry.display_size
    visible: list[PlacedGlyph] = []
    unseen: list[PlacedGlyph] = []
    hidden: list[Glyph] = []

    for order, glyph in enumerate(content.glyphs):
        if not order % _CANCEL_CHECK_INTERVAL:
            check_cancelled()

        placed = _place(glyph, order, matrix)

        mode = glyph.style.rendering_mode

        if (
            placed is None
            or EditabilityReason.HIDDEN_LAYER in glyph.reasons
            or not _is_on_page(placed, width, height)
        ):
            hidden.append(glyph)
        elif mode in _UNSEEN_MODES:
            hidden.append(glyph)

            if mode is TextRenderingMode.INVISIBLE:
                unseen.append(placed)
        else:
            visible.append(placed)

    return visible, unseen, hidden


def _place(glyph: Glyph, order: int, matrix) -> PlacedGlyph | None:
    a, b, c, d = matrix.a, matrix.b, matrix.c, matrix.d
    e, f = matrix.e, matrix.f
    origin, advance, quad = glyph.origin, glyph.advance, glyph.quad
    low, right, high = quad.bottom_left, quad.bottom_right, quad.top_left
    left_x = a * low.x + c * low.y + e
    left_y = b * low.x + d * low.y + f
    base_x = a * right.x + c * right.y + e - left_x
    base_y = b * right.x + d * right.y + f - left_y
    up_x = a * high.x + c * high.y + e - left_x
    up_y = b * high.x + d * high.y + f - left_y
    x = a * origin.x + c * origin.y + e
    y = b * origin.x + d * origin.y + f
    advance_x = a * advance.x + c * advance.y
    advance_y = b * advance.x + d * advance.y
    values = (x, y, left_x, left_y, base_x, base_y, up_x, up_y)

    # Karşılaştırma bu biçimde: NaN de sınırın dışında sayılır.
    if not all(
        abs(value) <= _COORDINATE_LIMIT
        for value in (*values, advance_x, advance_y)
    ):
        return None

    direction_x, direction_y = _direction(
        base_x, base_y, up_x, up_y, advance_x, advance_y
    )
    size = abs(direction_x * up_y - direction_y * up_x) or (
        math.hypot(advance_x, advance_y) * _ADVANCE_TO_SIZE
    )

    if size < _MIN_SIZE:
        return None

    text = glyph.text

    return PlacedGlyph(
        glyph,
        order,
        x,
        y,
        left_x,
        left_y,
        base_x,
        base_y,
        up_x,
        up_y,
        advance_x,
        advance_y,
        math.degrees(math.atan2(direction_y, direction_x)),
        size,
        type(text) is str and text.isspace(),
    )


def _direction(
    base_x: float,
    base_y: float,
    up_x: float,
    up_y: float,
    advance_x: float,
    advance_y: float,
) -> tuple[float, float]:
    """Alt kenar, harf aralığından (Tc) etkilenmediği için önce gelir."""
    for x, y in ((base_x, base_y), (up_y, -up_x), (advance_x, advance_y)):
        length = math.hypot(x, y)

        if length >= _MIN_SIZE:
            return x / length, y / length

    return 1.0, 0.0


def _is_on_page(item: PlacedGlyph, width: float, height: float) -> bool:
    left = item.left_x + min(item.base_x, 0) + min(item.up_x, 0)
    right = item.left_x + max(item.base_x, 0) + max(item.up_x, 0)
    bottom = item.left_y + min(item.base_y, 0) + min(item.up_y, 0)
    top = item.left_y + max(item.base_y, 0) + max(item.up_y, 0)

    return right >= 0 and left <= width and top >= 0 and bottom <= height


def remove_overprints(items: Iterable[PlacedGlyph]) -> list[PlacedGlyph]:
    """Aynı yere yeniden çizilen harften yalnızca en üstteki kalır."""
    cells: dict[tuple, PlacedGlyph] = {}
    dropped: set[int] = set()
    kept = []

    for item in items:
        kept.append(item)

        if item.is_space:
            continue

        limit = item.size * _OVERPRINT_DRIFT
        identity = (_identity(item.glyph), round(item.size, 1))
        column = math.floor(item.x / limit)
        row = math.floor(item.y / limit)

        for key in [
            (identity, column + across, row + up)
            for across in (-1, 0, 1)
            for up in (-1, 0, 1)
        ]:
            below = cells.get(key)

            if below is None:
                continue

            if math.hypot(item.x - below.x, item.y - below.y) <= limit:
                del cells[key]
                dropped.add(below.order)

        cells[identity, column, row] = item

    return [item for item in kept if item.order not in dropped]


def _identity(glyph: Glyph) -> object:
    if isinstance(glyph.text, Unresolved):
        return glyph.code, glyph.style.font

    return glyph.text
