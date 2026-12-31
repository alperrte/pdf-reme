"""Yeni metnin çevresiyle ilişkisi: tamamı görünüyor mu, eskiden değmediği bir
şeye değiyor mu, eski metnin izi kalıyor mu?

Hiçbir şey taşınmaz, küçültülmez veya sıkıştırılmaz: sığmayan metin
reddedilir."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property
from itertools import product
from math import ceil

import cv2
import numpy as np
from pikepdf import Array, Dictionary, Object

from pdf_reme.application.editing.refusal import EditRefusalReason as Refusal
from pdf_reme.domain.document.text import Glyph, TextRenderingMode
from pdf_reme.infrastructure.pdf.editing.page_view import (
    INK,
    PageView,
    differs,
    user_quads,
)
from pdf_reme.infrastructure.pdf.editing.pixel_area import PixelArea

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
_UNPAINTED_MODES = (TextRenderingMode.INVISIBLE, TextRenderingMode.CLIP)


@dataclass(frozen=True)
class EditSide:
    """Düzenlemenin bir yanı: önceki veya sonraki sayfa."""

    view: PageView
    # Sayfa, değişen komutlar boyamadan.
    rest: np.ndarray
    # Seçilen veya yazılan harfler ve onlarla kayan devam metni; boşluksuz.
    glyphs: list[Glyph]

    @cached_property
    def ink(self) -> np.ndarray:
        return differs(self.view.full, self.rest)

    @cached_property
    def quads(self) -> np.ndarray:
        return self.view.quads(self.glyphs)

    def shows_all(self) -> bool:
        """Her harfin yerinde o komutların mürekkebi var mı?"""
        # Dönük harfin çevre kutusuna giren komşu harf sayılmaz.
        return all(
            (area.crop(self.ink) & area.inside(quad)).any()
            for quad in self.quads
            for area in [PixelArea.around(quad[None])]
        )


def inked(glyphs: Iterable[Glyph]) -> list[Glyph]:
    return [
        glyph
        for glyph in glyphs
        if not isinstance(glyph.text, str) or not glyph.text.isspace()
    ]


def text_problem(old: EditSide, new: EditSide) -> Refusal | None:
    sizes = [
        [side.view.em(glyph) for glyph in side.glyphs] for side in (old, new)
    ]

    # Ölçüsü bulunamayan harf de (sıfır genişlikli im) denetlenemez.
    if any(size is None or size < _MIN_EM for side in sizes for size in side):
        return Refusal.TOO_SMALL_TO_VERIFY

    margin = _MARGIN + ceil(_WORD_GAP * max(sizes[0]))
    area = PixelArea.around(np.concatenate((new.quads, old.quads)), margin)

    if _leaves_trace(old, ceil(_TRACE_SHIFT * max(sizes[0]))):
        return Refusal.OLD_TEXT_TRACE

    others = _others_near(new, area)
    is_crowded, is_split = _spacing(old, new.glyphs, others)

    if not new.glyphs:
        return Refusal.WORD_SPLIT if is_split else None

    if _has_tiny(new, others):
        return Refusal.TOO_SMALL_TO_VERIFY

    darkness, other_darkness = new.view.ink(area, new.glyphs, others)
    old_ink = old.view.ink(area, old.glyphs)[0] >= _STRONG
    ink, other_ink = darkness >= _STRONG, other_darkness >= _STRONG

    if (ink & other_ink).sum() > _STRAY_PIXELS and _hits_text(
        new, area, old_ink, ink, others
    ):
        return Refusal.TEXT_OVERLAP

    if _is_hidden(new, area, darkness):
        return Refusal.HIDDEN_RESULT

    if is_crowded:
        return Refusal.WORDS_MERGED

    if is_split:
        return Refusal.WORD_SPLIT

    if _hits_drawing(old, new, area, old_ink, ink & (other_darkness <= INK)):
        return Refusal.DRAWING_OVERLAP

    if _is_under_annotation(new):
        return Refusal.UNDER_ANNOTATION

    return None


def _leaves_trace(old: EditSide, shift: int) -> bool:
    """Metin çizilmeden de altında veya üstünde onun şekli görünüyor mu?
    Gölgesi, dış çizgisi veya taranmış aslı çizim olan metin değişince eskisi
    okunur kalır."""
    area = PixelArea.around(old.quads, shift + 2 * _TRACE_GROWTH)
    rest = area.crop(old.rest)

    if not _has_contrast(rest):
        return False

    ink = old.view.ink(area, old.glyphs)[0].astype(np.uint8)
    inner = (slice(shift, -shift),) * 2

    for growth in range(_TRACE_GROWTH + 1):
        shape = _grown(ink, growth)
        around = _grown((shape >= _FAINT).astype(np.uint8), _TRACE_GROWTH + 1)

        for channel in np.moveaxis(rest, 2, 0):
            if not _has_contrast(channel):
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


def _has_contrast(image: np.ndarray) -> bool:
    return bool((np.ptp(image, axis=(0, 1)) > INK).any())


def _grown(mask: np.ndarray, pixels: int) -> np.ndarray:
    size = 2 * pixels + 1

    return cv2.dilate(
        mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    )


def _has_tiny(side: EditSide, texts: Sequence[Glyph]) -> bool:
    """Yeni metnin değdiği yerde ölçülemeyecek kadar küçük yazı var mı?
    Ölçüsü hiç bulunamayan yazı ise çizim sayılarak denetlenir."""
    tiny = [
        glyph
        for glyph in texts
        if (size := side.view.em(glyph)) is not None and size < _MIN_EM
    ]

    return bool(tiny) and _touches_any(side.quads, side.view.quads(tiny))


def _touches_any(quads: np.ndarray, others: np.ndarray) -> bool:
    return any(
        PixelArea.around(quad[None]).touches(others).any() for quad in quads
    )


def _others_near(side: EditSide, area: PixelArea) -> list[Glyph]:
    own = set(map(id, side.glyphs))
    others = [
        glyph
        for glyph in inked(side.view.content.glyphs)
        if id(glyph) not in own
        and glyph.style.rendering_mode not in _UNPAINTED_MODES
    ]
    touching = area.touches(side.view.quads(others))

    return [
        glyph
        for glyph, is_near in zip(others, touching, strict=True)
        if is_near
    ]


def _is_hidden(side: EditSide, area: PixelArea, darkness: np.ndarray) -> bool:
    """Tek başına çizilseydi görünecek her harf, sayfada da bütünüyle
    görünüyor mu?"""
    drawn = area.crop(side.ink)
    on_page = area.crop(np.ones(side.ink.shape, bool))
    colors = area.crop(side.view.full).astype(np.int16)
    strong = darkness >= _STRONG

    if not (strong & drawn).any():
        return True

    color = np.median(colors[strong & drawn], axis=0)
    is_same_color = on_page & (np.abs(colors - color).max(axis=2) <= INK)
    # Harfin kutusundan taşan uçları da sayılır.
    outside = np.ones(area.shape, bool)

    for quad in side.quads:
        near = PixelArea.around(quad[None])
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
    new: EditSide,
    area: PixelArea,
    old_ink: np.ndarray,
    ink: np.ndarray,
    others: Sequence[Glyph],
) -> bool:
    """Değdiği metinlerden birine eskisinden fazla mı değiyor?"""
    commands: dict[object, list[Glyph]] = {}

    for glyph in others:
        commands.setdefault(glyph.source, []).append(glyph)

    groups = list(commands.values())

    for glyphs, darkness in zip(
        groups, new.view.ink(area, *groups), strict=True
    ):
        other = darkness >= _STRONG
        before, after = (old_ink & other).sum(), (ink & other).sum()

        if after > before + _STRAY_PIXELS and not (
            before > _STRAY_PIXELS
            and _is_background(new.view, glyphs, new.glyphs[0])
        ):
            return True

    return False


def _is_background(
    view: PageView, glyphs: Iterable[Glyph], text: Glyph
) -> bool:
    measured = next(
        (axes for glyph in glyphs if (axes := view.axes(glyph)) is not None),
        None,
    )

    if measured is None:
        return False

    size, direction = _measure(measured)
    text_size, text_direction = _measure(view.axes(text))

    return bool(
        size >= _BACKGROUND_RATIO * text_size
        or direction @ text_direction < _SAME_DIRECTION
    )


def _measure(axes: np.ndarray) -> tuple[float, np.ndarray]:
    """Kullanıcı uzayındaki yazı boyutu ve yönü."""
    right, up = axes

    return float(np.linalg.norm(up)), right / np.linalg.norm(right)


def _spacing(
    old: EditSide, new: Sequence[Glyph], others: Sequence[Glyph]
) -> tuple[bool, bool]:
    """Aynı satırda yerinde kalan sonraki metinle aradaki kelime boşluğu
    kapandı mı, bitişik olan metin ayrıldı mı?"""
    size, direction = _measure(old.view.axes(old.glyphs[0]))
    across = np.array((-direction[1], direction[0]))
    own = user_quads(old.glyphs)
    middle = own[0].mean(axis=0) @ across
    old_start, old_end = (own @ direction).min(), (own @ direction).max()
    word_gap = _WORD_GAP * size
    is_crowded = is_split = follows_text = False
    following = []

    for quad in user_quads(others):
        along, height = quad @ direction, quad @ across

        if not height.min() <= middle <= height.max():
            continue

        if along.mean() > old_end:
            following.append(along.min())
        elif along.mean() < old_start:
            follows_text |= old_start - along.max() < word_gap

    if new:
        new_end = (user_quads(new) @ direction).max()
    else:
        # Kelimenin başı silinince kalanı bölünmez.
        new_end = old_start if follows_text else old_end

    for start in following:
        old_gap, new_gap = start - old_end, start - new_end
        is_crowded |= new_gap < min(old_gap, word_gap) - _GAP_TOLERANCE * size
        is_split |= -_KERNING * size < old_gap < word_gap <= new_gap

    return bool(is_crowded), bool(is_split)


def _hits_drawing(
    old: EditSide,
    new: EditSide,
    area: PixelArea,
    old_ink: np.ndarray,
    ink: np.ndarray,
) -> bool:
    """Yeni harflerin altında veya aralarında, eski metnin değmediği bir renk
    var mı? Tablo çizgisi, görsel, renkli kutunun kenarı."""
    rest = area.crop(new.rest).astype(np.int16)
    old_band, band = (area.inside(_band(side)) for side in (old, new))
    # Eğik yazıda satır, piksel satırı değildir.
    x, y = old.quads[0][1] - old.quads[0][0]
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


def _band(side: EditSide) -> np.ndarray:
    """Harflerin ilkinden sonuncusuna, aralarını da örten ince şerit; piksel
    koordinatında."""
    first = side.glyphs[0]
    axes = side.view.axes(first)
    direction = _measure(axes)[1]
    start = np.array((first.origin.x, first.origin.y))
    along = np.array(
        [
            (glyph.origin.x + step * glyph.advance.x, glyph.origin.y + step * glyph.advance.y)
            for glyph in side.glyphs
            for step in (0, 1)
        ]
    )
    along = (along - start) @ direction
    low, high = along.min(), along.max()

    return side.view.pixels(
        np.array(
            [
                start + direction * at + axes[1] * height
                for at, height in (
                    (low, _BAND[0]),
                    (high, _BAND[0]),
                    (high, _BAND[1]),
                    (low, _BAND[1]),
                )
            ]
        )
    )


def _meets_new_color(
    rest: np.ndarray, before: np.ndarray, after: np.ndarray, is_straight: bool
) -> bool:
    """`before` ve `after`: eski ve yeni metnin kapladığı pikseller. Satır
    boyunca süren alt çizgiye eski metin de değiyorsa yeni metin değebilir."""
    if not before.any():
        return True

    is_new = after & _is_other_color(rest, np.median(rest[before], axis=0))

    if is_straight:
        for line, was, now in zip(rest, before, is_new, strict=True):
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


def _is_under_annotation(side: EditSide) -> bool:
    """QtPdf form alanlarını çizmediği, görünümü yazılmamış açıklamaları da
    her görüntüleyici kendisi çizdiği için yalnızca yerlerine bakılır."""
    annotations = side.view.page.get("/Annots")
    boxes = [
        ((left, bottom), (right, bottom), (right, top), (left, top))
        for annotation in (
            annotations if isinstance(annotations, Array) else ()
        )
        if isinstance(annotation, Dictionary) and _covers_text(annotation)
        for left, bottom, right, top in [map(float, annotation["/Rect"])]
    ]

    return bool(boxes) and _touches_any(
        side.quads, side.view.pixels(np.array(boxes))
    )


def _covers_text(annotation: Object) -> bool:
    return (
        str(annotation.get("/Subtype", "")) not in _FLAT_ANNOTATIONS
        and not int(annotation.get("/F", 0)) & _HIDDEN_FLAGS
    )
