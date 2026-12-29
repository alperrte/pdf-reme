"""Yeni metnin veya görselin çevresiyle ilişkisi: tamamı görünüyor mu, eskiden
değmediği bir şeye değiyor mu?

Bulunan sorunun adı döner; sorun yoksa None. Hiçbir şey taşınmaz, küçültülmez
veya sıkıştırılmaz: sığmayan düzenleme reddedilir."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import product
from math import ceil

import cv2
import numpy as np
import pikepdf

from .engines import display_quads
from .reader import INVISIBLE_MODES, Glyph, PageContent, TextShow
from .visibility import INK, Area, DrawnLayer, glyph_ink

HIDDEN = "yeni içerik görünmüyor"
_TEXT_HIT = "yeni metin başka bir metne değiyor"
_TRACED = "eski metnin gölgesi veya dış çizgisi yerinde kalıyor"
_CROWDED = "yeni metin sonraki kelimeyle birleşiyor"
_SPLIT = "seçilmeyen kelime ikiye bölünüyor"
_DRAWING_HIT = "yeni metin başka bir çizime değiyor"
_ANNOTATION_HIT = "yeni içerik bir ek açıklamanın altında kalıyor"
_IMAGE_HIT = "görsel metne değiyor"
_CAPTION_LOST = "görselin üstündeki metin görünmez oluyor"
_TOO_SMALL = "metin denetlenemeyecek kadar küçük çiziliyor"

# Tek başına çizilen harfte bu koyuluk (0-255), harfin kendisidir; daha azı
# kenar yumuşatmasıdır.
_STRONG = 128
# Harfin silik kenarları da bu koyuluktan sonra sayılır.
_FAINT = 64
# Kenar yumuşatmanın iki çizimde farklı düşebileceği piksel sayısı.
_STRAY_PIXELS = 2
# Harfin, aynı renkteki alt çizgi gibi bir çizimin üstüne denk gelebilecek payı.
_SAME_COLOR_SHARE = 0.2
# QtPdf aynı harfi iki çizimde komşu piksellere yuvarlayabilir.
_ROUNDED_SHIFTS = tuple(product((0, -1, 1), repeat=2))
# Görselin eskisinden fazla örtülebilecek payı.
_HIDDEN_SHARE = 0.005
_MARGIN = 8
# Bundan küçük çizilen yazının mürekkebi güvenle ölçülemez (piksel).
_MIN_EM = 8
# Yeni metnin ortasından geçen bandın alt ve üst sınırı (yazı boyutu oranı):
# harflerin arasından geçen bir çizgi de metni böler.
_BAND = (0.1, 0.5)
# Kelime arası sayılan en dar boşluk ve yuvarlama payı (yazı boyutu oranı).
_WORD_GAP = 0.18
_GAP_TOLERANCE = 0.02
# Harf çifti aralığı aynı kelimenin harflerini en çok bu kadar bindirir; daha
# fazla binen iki metin ayrı kelimelerdir.
_KERNING = 0.12
# Eski metnin çizim olarak duran izi: harften en çok bu kadar kalın (piksel),
# en çok bu kadar kaymış (yazı boyutu oranı); benzerliği en az bu.
_TRACE_GROWTH = 3
_TRACE_SHIFT = 0.1
_TRACE_LIKENESS = 0.4
_ROUNDOFF = 0.01
# Bu kadar büyük veya başka yöndeki metin (filigran) zemindir.
_BACKGROUND_RATIO = 2.0
_SAME_DIRECTION = 0.99
# Metni örtmeyen ek açıklamalar.
_FLAT_ANNOTATIONS = frozenset(
    {"/Link", "/Popup", "/Highlight", "/Underline", "/StrikeOut", "/Squiggly"}
)
_HIDDEN_FLAGS = 2 | 32


@dataclass(frozen=True)
class PageSide:
    """Düzenlemenin bir yanı: önceki veya sonraki sayfa."""

    pdf: pikepdf.Pdf
    content: PageContent
    layer: DrawnLayer
    # Seçilen veya yazılan harfler ve onlarla kayan devam metni; boşluksuz.
    glyphs: list[Glyph]

    @property
    def page(self) -> pikepdf.Page:
        return self.pdf.pages[self.content.index]

    def pixels(self, glyphs: Iterable[Glyph]) -> np.ndarray:
        return self.layer.pixels(display_quads(self.page, glyphs))

    def ink(self, area: Area, *groups: Sequence[Glyph]) -> list[np.ndarray]:
        return glyph_ink(self.pdf, self.layer, area, groups)


def inked(glyphs: Iterable[Glyph]) -> list[Glyph]:
    return [glyph for glyph in glyphs if not (glyph.text or "").isspace()]


def text_problem(old: PageSide, new: PageSide) -> str | None:
    em = min(_em(side.layer, glyph) for side in (old, new) for glyph in side.glyphs)

    if em < _MIN_EM:
        return _TOO_SMALL

    quads, old_quads = new.pixels(new.glyphs), new.pixels(old.glyphs)
    margin = _MARGIN + ceil(
        _WORD_GAP * max(_em(old.layer, glyph) for glyph in old.glyphs)
    )
    area = Area.around(np.concatenate((quads, old_quads)), margin)

    if _leaves_trace(old):
        return _TRACED

    others = _others_near(new, area)
    is_crowded, is_split = _spacing(old.glyphs, new.glyphs, others)

    if not new.glyphs:
        return _SPLIT if is_split else None

    if _has_tiny(new, others, quads):
        return _TOO_SMALL

    darkness, other_darkness = new.ink(area, new.glyphs, others)
    ink, other_ink = darkness >= _STRONG, other_darkness >= _STRONG

    if (ink & other_ink).sum() > _STRAY_PIXELS and _hits_text(
        old, new, area, ink, others
    ):
        return _TEXT_HIT

    if _is_hidden(new.layer, area, quads, darkness):
        return HIDDEN

    if is_crowded:
        return _CROWDED

    if is_split:
        return _SPLIT

    if _hits_drawing(old, new, area, ink & (other_darkness <= INK)):
        return _DRAWING_HIT

    if annotations_over(new.page, new.layer, quads).any():
        return _ANNOTATION_HIT

    return None


def _leaves_trace(old: PageSide) -> bool:
    """Metin çizilmeden de altında veya üstünde onun şekli görünüyor mu?
    Gölgesi, dış çizgisi veya taranmış aslı çizim olan metin değişince eskisi
    okunur kalır."""
    shift = ceil(_TRACE_SHIFT * max(_em(old.layer, item) for item in old.glyphs))
    quads = old.pixels(old.glyphs)
    area = Area.around(quads, shift + 2 * _TRACE_GROWTH)
    ink = old.ink(area, old.glyphs)[0].astype(np.uint8)
    rest = area.crop(old.layer.rest)
    inner = (slice(shift, -shift),) * 2

    for growth in range(_TRACE_GROWTH + 1):
        shape = _grown(ink, growth)
        around = _grown((shape >= _FAINT).astype(np.uint8), _TRACE_GROWTH + 1)

        for channel in np.moveaxis(rest, 2, 0):
            if np.ptp(channel) <= INK:
                continue

            likeness = cv2.matchTemplate(
                channel.astype(np.float32),
                shape[inner].astype(np.float32),
                cv2.TM_CCOEFF_NORMED,
                mask=around[inner].astype(np.float32),
            )
            # Düz renkli yerde benzerlik tanımsız veya birden büyük çıkar.
            likeness = np.abs(likeness)

            if (
                (likeness >= _TRACE_LIKENESS) & (likeness <= 1 + _ROUNDOFF)
            ).any():
                return True

    return False


def _grown(mask: np.ndarray, pixels: int) -> np.ndarray:
    size = 2 * pixels + 1

    return cv2.dilate(
        mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    )


def _em(layer: DrawnLayer, glyph: Glyph) -> float:
    """Yazı boyutunun ekrandaki piksel karşılığı."""
    _, _, c, d, _, _ = glyph.show.matrix
    up = np.array((c, d)) * glyph.show.state.size

    return float(
        np.linalg.norm(up @ layer.frame.to_display[:2, :2] * layer.scale)
    )


def _has_tiny(
    side: PageSide, texts: Sequence[Glyph], quads: np.ndarray
) -> bool:
    """`quads` piksel alanlarından birine değen, ölçülemeyecek kadar küçük
    yazı var mı?"""
    tiny = [glyph for glyph in texts if _em(side.layer, glyph) < _MIN_EM]

    return bool(tiny) and any(
        Area.around(quad[None], 0).touches(side.pixels(tiny)).any()
        for quad in quads
    )


def _others_near(side: PageSide, area: Area) -> list[Glyph]:
    own = set(side.glyphs)
    others = [
        glyph
        for glyph in inked(side.content.glyphs)
        if glyph not in own and glyph.show.state.mode not in INVISIBLE_MODES
    ]
    touching = area.touches(side.pixels(others))

    return [glyph for glyph, is_near in zip(others, touching) if is_near]


def _is_hidden(
    layer: DrawnLayer, area: Area, quads: np.ndarray, darkness: np.ndarray
) -> bool:
    """Tek başına çizilseydi görünecek her harf, sayfada da bütünüyle
    görünüyor mu?"""
    drawn = area.crop(layer.ink)
    on_page = area.crop(np.ones(layer.ink.shape, bool))
    colors = area.crop(layer.full)
    strong = darkness >= _STRONG

    if not (strong & drawn).any():
        return True

    color = np.median(colors[strong & drawn], axis=0)
    is_same_color = on_page & (np.abs(colors - color).max(axis=2) <= INK)
    # Harfin kutusundan taşan uçları da sayılır.
    outside = np.ones(area.shape, bool)

    for quad in quads:
        near = Area.around(quad[None], 0)
        part = area.slices(near)
        inside = near.inside(quad)
        outside[part] &= ~inside
        dark = np.where(inside, darkness[part], 0)

        if all(
            _is_cut(dark, drawn[moved], is_same_color[moved])
            for moved in (
                area.slices(near.shifted(*shift)) for shift in _ROUNDED_SHIFTS
            )
        ):
            return True

    missing = strong & outside & ~drawn & ~is_same_color

    return bool(missing.sum() > _STRAY_PIXELS)


def _is_cut(
    darkness: np.ndarray, drawn: np.ndarray, is_same_color: np.ndarray
) -> bool:
    """Harfin bütün koyu pikselleri ve silik kenarları yerinde değil mi?"""
    half = darkness.max(initial=0) / 2
    strong = darkness >= max(INK, min(_STRONG, half))
    faint = darkness >= max(INK, min(_FAINT, half))
    size, missing = strong.sum(), strong & ~drawn

    return bool(
        not size
        or missing.sum() == size
        or missing.sum() > max(_STRAY_PIXELS, _SAME_COLOR_SHARE * size)
        or (missing & ~is_same_color).any()
        or (faint & ~drawn & ~is_same_color).sum() > _STRAY_PIXELS
    )


def _hits_text(
    old: PageSide,
    new: PageSide,
    area: Area,
    ink: np.ndarray,
    others: Sequence[Glyph],
) -> bool:
    """Değdiği metinlerden birine eskisinden fazla mı değiyor?"""
    by_show: dict[TextShow, list[Glyph]] = {}

    for glyph in others:
        by_show.setdefault(glyph.show, []).append(glyph)

    old_ink = old.ink(area, old.glyphs)[0] >= _STRONG

    for show, darkness in zip(by_show, new.ink(area, *by_show.values())):
        other = darkness >= _STRONG
        before, after = (old_ink & other).sum(), (ink & other).sum()

        if after > before + _STRAY_PIXELS and not (
            before > _STRAY_PIXELS and _is_background(show, new.glyphs[0].show)
        ):
            return True

    return False


def _is_background(show: TextShow, text: TextShow) -> bool:
    size, direction = _measure(show)
    text_size, text_direction = _measure(text)

    return (
        size >= _BACKGROUND_RATIO * text_size
        or direction @ text_direction < _SAME_DIRECTION
    )


def _measure(show: TextShow) -> tuple[float, np.ndarray]:
    """Kullanıcı uzayındaki yazı boyutu ve yönü."""
    a, b, c, d, _, _ = show.matrix

    return (
        abs(show.state.size) * float(np.hypot(c, d)),
        np.array((a, b)) / (np.hypot(a, b) or 1.0),
    )


def _spacing(
    old: Sequence[Glyph], new: Sequence[Glyph], others: Sequence[Glyph]
) -> tuple[bool, bool]:
    """Aynı satırda yerinde kalan sonraki metinle aradaki kelime boşluğu
    kapandı mı, bitişik olan metin ayrıldı mı?"""
    size, direction = _measure(old[0].show)

    if old[0].show.state.size * old[0].show.state.scale < 0:
        direction = -direction

    across = np.array((-direction[1], direction[0]))
    own = np.array([glyph.quad for glyph in old])
    middle = own[0].mean(axis=0) @ across
    old_start, old_end = (own @ direction).min(), (own @ direction).max()
    word_gap = _WORD_GAP * size
    is_crowded = is_split = follows_text = False
    following = []

    for glyph in others:
        quad = np.array(glyph.quad)
        along, height = quad @ direction, quad @ across

        if not height.min() <= middle <= height.max():
            continue

        if along.mean() > old_end:
            following.append(along.min())
        elif along.mean() < old_start:
            follows_text |= old_start - along.max() < word_gap

    if new:
        new_end = (np.array([glyph.quad for glyph in new]) @ direction).max()
    else:
        # Kelimenin başı silinince kalanı bölünmez.
        new_end = old_start if follows_text else old_end

    for start in following:
        old_gap, new_gap = start - old_end, start - new_end
        is_crowded |= new_gap < min(old_gap, word_gap) - _GAP_TOLERANCE * size
        is_split |= -_KERNING * size < old_gap < word_gap <= new_gap

    return is_crowded, is_split


def _hits_drawing(
    old: PageSide, new: PageSide, area: Area, ink: np.ndarray
) -> bool:
    """Yeni harflerin altında veya aralarında, eski metnin değmediği bir renk
    var mı? Tablo çizgisi, görsel, renkli kutunun kenarı."""
    rest = area.crop(new.layer.rest).astype(np.int16)
    old_ink = old.ink(area, old.glyphs)[0] >= _STRONG
    old_band, band = (
        area.inside(side.layer.pixels(_band(side))) for side in (old, new)
    )
    # Eğik yazıda satır, piksel satırı değildir.
    a, b, _, _, _, _ = old.glyphs[0].show.matrix
    x, y = np.array((a, b)) @ new.layer.frame.to_display[:2, :2]
    is_straight = min(abs(x), abs(y)) <= (1 - _SAME_DIRECTION) * max(
        abs(x), abs(y)
    )

    if is_straight and abs(y) > abs(x):
        rest = np.moveaxis(rest, 1, 0)
        old_ink, ink, old_band, band = old_ink.T, ink.T, old_band.T, band.T

    return any(
        _meets_new_color(rest, before, after, is_straight)
        for before, after in ((old_ink, ink), (old_band, band))
    )


def _band(side: PageSide) -> np.ndarray:
    """Harflerin ilkinden sonuncusuna, aralarını da örten ince şerit; ekran
    uzayında."""
    first = side.glyphs[0]
    direction = _measure(first.show)[1]
    start = np.array(first.origin)
    along = np.array(
        [point for glyph in side.glyphs for point in (glyph.origin, glyph.end)]
    )
    along = (along - start) @ direction
    _, _, c, d, _, _ = first.show.matrix
    up = np.array((c, d)) * first.show.state.size
    points = [
        start + direction * at + up * height
        for at, height in (
            (along.min(), _BAND[0]),
            (along.max(), _BAND[0]),
            (along.max(), _BAND[1]),
            (along.min(), _BAND[1]),
        )
    ]
    matrix = side.layer.frame.to_display

    return np.array(points) @ matrix[:2, :2] + matrix[2, :2]


def _meets_new_color(
    rest: np.ndarray, before: np.ndarray, after: np.ndarray, is_straight: bool
) -> bool:
    """`before` ve `after`: eski ve yeni metnin kapladığı pikseller. Satır
    boyunca süren alt çizgiye eski metin de değiyorsa yeni metin değebilir."""
    if not before.any():
        return True

    is_new = after & _is_other_color(rest, np.median(rest[before], axis=0))

    if is_straight:
        for line, was, now in zip(rest, before, is_new):
            if was.any():
                now &= _is_other_color(line, np.median(line[was], axis=0))
                # Eski metnin olduğu yerde, altındaki her renk eskidir.
                inside = now & _between(was)
                now[inside] = (
                    np.abs(line[inside][:, None] - line[was][None])
                    .max(axis=2)
                    .min(axis=1)
                    > INK
                )

    return bool(is_new.sum() > _STRAY_PIXELS)


def _between(mask: np.ndarray) -> np.ndarray:
    """İlk ve son dolu pikselin arası."""
    filled = np.flatnonzero(mask)
    result = np.zeros_like(mask)
    result[filled[0] : filled[-1] + 1] = True

    return result


def _is_other_color(colors: np.ndarray, color: np.ndarray) -> np.ndarray:
    return np.abs(colors - color).max(axis=-1) > INK


def annotations_over(
    page: pikepdf.Page, layer: DrawnLayer, quads: np.ndarray
) -> np.ndarray:
    """Her ek açıklama `quads` piksel alanlarından birine değiyor mu? QtPdf
    form alanlarını çizmediği, görünümü yazılmamış açıklamaları da her
    görüntüleyici kendisi çizdiği için yalnızca yerlerine bakılır."""
    boxes = [
        [(left, bottom), (right, bottom), (right, top), (left, top)]
        for annotation in page.obj.get("/Annots", ())
        if str(annotation.get("/Subtype", "")) not in _FLAT_ANNOTATIONS
        and not int(annotation.get("/F", 0)) & _HIDDEN_FLAGS
        for left, bottom, right, top in [map(float, annotation["/Rect"])]
    ]

    if not boxes or not len(quads):
        return np.zeros(len(boxes), bool)

    points = np.array(boxes, dtype=float).reshape(-1, 2)
    matrix = layer.frame.to_display
    placed = points @ matrix[:2, :2] + matrix[2, :2]
    corners = layer.pixels(placed.reshape(-1, 4, 2))

    return np.logical_or.reduce(
        [Area.around(quad[None], 0).touches(corners) for quad in quads]
    )


def image_problem(
    old: PageSide,
    new: PageSide,
    old_quad: np.ndarray,
    new_quad: np.ndarray,
    old_shown: np.ndarray,
    new_shown: np.ndarray,
) -> str | None:
    """`shown`: görselin sayfada görünen pikselleri (bkz. `shown_area`)."""
    layer = new.layer
    old_pixels, pixels = layer.pixels(old_quad), layer.pixels(new_quad)

    if (
        _hidden_share(pixels, new_shown)
        > _hidden_share(old_pixels, old_shown) + _HIDDEN_SHARE
    ):
        return HIDDEN

    area = Area.around(pixels[None], 0)
    texts = _others_near(new, area)

    if _has_tiny(new, texts, pixels[None]):
        return _TOO_SMALL

    (darkness,) = new.ink(area, texts)
    newly_covered = area.inside(pixels) & ~area.inside(old_pixels)

    if ((darkness >= _STRONG) & newly_covered).sum() > _STRAY_PIXELS:
        return _IMAGE_HIT

    before, after = (
        annotations_over(new.page, layer, quad[None])
        for quad in (old_pixels, pixels)
    )

    return _ANNOTATION_HIT if (after & ~before).any() else None


def caption_problem(
    old: PageSide, new: PageSide, old_quad: np.ndarray
) -> str | None:
    """Görselin üstünde okunan metin, görsel değişince zeminin renginde mi
    kalıyor?"""
    quad = new.layer.pixels(old_quad)[None]
    texts = _others_near(new, Area.around(quad, 0))

    if not texts:
        return None

    quads = new.pixels(texts)
    area = Area.around(np.concatenate((quad, quads)), 0)
    (darkness,) = new.ink(area, texts)
    images = [area.crop(side.layer.full) for side in (old, new)]

    for quad in quads:
        near = Area.around(quad[None], 0)
        part = area.slices(near)
        inside = near.inside(quad)
        letter = inside & (darkness[part] >= _STRONG)
        ground = inside & (darkness[part] <= INK)

        if not letter.any() or not ground.any():
            continue

        was_seen, is_seen = (
            _is_other_color(
                np.median(image[part][letter], axis=0),
                np.median(image[part][ground], axis=0),
            )
            for image in images
        )

        if was_seen and not is_seen:
            return _CAPTION_LOST

    return None


def _hidden_share(quad: np.ndarray, shown: np.ndarray) -> float:
    area = Area.around(quad[None], 0)
    inside = area.inside(quad, border=1.0)

    return float((inside & ~area.crop(shown)).sum() / max(1, inside.sum()))
