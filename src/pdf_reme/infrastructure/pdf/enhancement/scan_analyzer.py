"""Taranmış sayfanın ölçülmesi: kâğıt, mürekkep, resim alanları, tarayıcı
kenarları ve eğiklik. Ölçümler küçültülmüş kopyalarda yapılır."""

import math
from dataclasses import dataclass
from functools import reduce

import cv2
import numpy as np

from pdf_reme.application.enhancement.analysis import ScanPageAnalysis
from pdf_reme.application.enhancement.options import MAX_SKEW_ANGLE

MM_PER_INCH = 25.4
_INK_DPI = 150
_PAPER_DPI = 25
_MAX_DETAIL_PIXELS = 10_000_000

# Kâğıt yüzeyi: harfleri silen kapama penceresi.
_TEXT_CLOSING_MM = 7.0
# Gölge bundan yavaş koyulaşır; daha dik geçiş resim kenarıdır.
_SHADOW_SLOPE_PER_MM = 0.012
# Kâğıttan bu kadar koyu olan ve kapama ile silinmeyen alan resimdir.
_PICTURE_DARKNESS = 0.12
_MIN_PICTURE_MM = 9.0
_MIN_PAPER = 0.2
# Çevresinden koyu ama dokusuz ve geniş alan resim değil, kâğıttır:
# beyaz zemindeki sararmış sayfa, cilt gölgesi.
_SHEET_TEXTURE = 0.02
_MIN_SHEET_RATIO = 0.25
_MIN_SHEET_LEVEL = 0.35
# Gölge kenardan başlar, yumuşaktır ve kâğıdın renginden sapmaz.
_SHADOW_TEXTURE = 0.06
_MIN_SHADOW_RATIO = 0.25
_SHADOW_COLOR_DISTANCE = 0.1
# Tarayıcının bıraktığı koyu kenar: kenara değer ve ince bir bant kaplar.
_EDGE_DARKNESS = 0.42
# Kapağın gölgesi renksizdir; renkli bant, belgenin tasarımıdır.
_EDGE_COLOR_DISTANCE = 0.12
# İçinde bu kadar (mm²) açık bölge varsa üzerinde yazı veya logo vardır.
_MAX_EDGE_HOLE_MM2 = 1.5
_EDGE_BAND_RATIO = 0.12
_INK_DARKNESS = 0.18
_MIN_CONTENT_PIXELS = 60
# Kâğıdın kendi tonundan bu kadar uzaklaşan piksel renklidir.
# Sınır düşüktür: ince renkli çizgi veya imza griye dönmesindense gri bir
# sayfanın renkli kalması yeğdir.
_COLOR_DISTANCE = 0.1
_COLOR_RATIO = 0.0004
_WEAK_COLOR_DISTANCE = 0.08
_WEAK_COLOR_RATIO = 0.03

_COARSE_STEP = 0.5
_FINE_STEP = 0.05
_MIN_SKEW = 0.1
_MAX_SKEW_POINTS = 80_000
_MIN_SKEW_POINTS = 400
# En iyi açının puanı, ortanca açınınkinden en az bu kat yüksek olmalı.
_MIN_SKEW_CONFIDENCE = 1.35


@dataclass(frozen=True)
class ScanMeasurements:
    summary: ScanPageAnalysis
    # Kâğıdın her noktadaki rengi, 0-1; kanal ekseni son eksendir.
    paper: np.ndarray
    # Resim alanı 1, metin ve kâğıt 0.
    picture: np.ndarray
    # Silinecek tarayıcı kenarı 1.
    edges: np.ndarray
    # Kâğıda bölünmüş en koyu mürekkep, 0-1.
    ink: float
    # İçeriği saran dışbükey çokgenin, görüntüye oranlı (x, aşağı y)
    # köşeleri; boş sayfada None.
    content: np.ndarray | None


def measure_scan(
    pixels: np.ndarray,
    dpi: tuple[float, float],
    is_bilevel: bool,
) -> ScanMeasurements:
    """`dpi`: yatay ve dikey çözünürlük."""
    color = pixels if pixels.ndim == 3 else pixels[..., None]
    detail = _shrink(color, dpi, _INK_DPI)
    coarse = _coarse_paper(detail)
    gray = channel_mean(coarse)
    edges = _scanner_edges(detail, gray.shape)
    picture = _pictures(coarse, _paper_surface(gray), edges)
    paper = _fill_paper(coarse, np.maximum(picture, edges))

    size = detail.shape[1::-1]
    paper_detail = _resize(paper, size)
    normalized = np.minimum(1.0, detail / paper_detail)
    level = channel_mean(normalized)
    ignored = _resize(edges, size) > 0.05
    level[ignored] = 1.0
    in_picture = _resize(picture, size) > 0.3
    ink = _ink_level(level, ~in_picture)
    # Soluk yazı da mürekkep sayılsın diye sınır, ölçülen mürekkebe iner.
    darkness = min(_INK_DARKNESS, max(_INK_DARKNESS / 2, (1 - ink) / 2))
    ink_mask = (level < 1 - darkness) & ~in_picture
    paper_gray = channel_mean(paper)
    usable = (picture < 0.5) & (edges < 0.5)
    levels = paper_gray[usable] if usable.any() else paper_gray.ravel()
    paper_level = float(np.median(levels))
    low, high = np.percentile(levels, (3, 97))
    paper_color = np.median(paper.reshape(-1, paper.shape[2]), axis=0)

    summary = ScanPageAnalysis(
        is_bilevel=is_bilevel,
        has_color=_has_color(normalized, ignored),
        paper_level=paper_level,
        ink_level=ink * paper_level,
        unevenness=float(high - low),
        paper_tint=float(paper_color.max() - paper_color.min()),
        noise=_paper_noise(pixels, dpi, paper_level),
        picture_ratio=float((picture > 0.5).mean()),
        skew_correction=_skew_correction(ink_mask),
        dpi=min(dpi),
    )

    return ScanMeasurements(
        summary,
        paper,
        picture,
        edges,
        ink,
        _content_hull(ink_mask | in_picture),
    )


def channel_mean(pixels: np.ndarray) -> np.ndarray:
    """Kanalların ortalaması. Bu üç işlev, NumPy'nin aynı sonucu veren
    `axis=2` küçültmelerinden iki ile beş kat hızlıdır."""
    planes = cv2.split(pixels)

    return sum(planes[1:], planes[0]) / len(planes)


def channel_max(pixels: np.ndarray) -> np.ndarray:
    return reduce(np.maximum, cv2.split(pixels))


def channel_min(pixels: np.ndarray) -> np.ndarray:
    return reduce(np.minimum, cv2.split(pixels))


def _shrink(
    pixels: np.ndarray,
    dpi: tuple[float, float],
    target: float,
) -> np.ndarray:
    """Eşit çözünürlüklü, 0-1 arası kopya; asla büyütülmez."""
    height, width = pixels.shape[:2]
    # Düşük çözünürlüklü dev sayfada bellek sınırlı kalmalı.
    affordable = (_MAX_DETAIL_PIXELS * dpi[0] * dpi[1] / (width * height)) ** 0.5
    target = min(target, affordable, *dpi)
    size = (
        max(8, round(width * target / dpi[0])),
        max(8, round(height * target / dpi[1])),
    )

    return _resize(pixels, size).astype(np.float32) / 255


def _resize(pixels: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    shrinks = size[0] < pixels.shape[1]
    resized = cv2.resize(
        pixels,
        size,
        interpolation=cv2.INTER_AREA if shrinks else cv2.INTER_LINEAR,
    )

    # OpenCV tek kanallı eksenini düşürür.
    if pixels.ndim == 3 and resized.ndim == 2:
        return resized[..., None]

    return resized


def _coarse_paper(detail: np.ndarray) -> np.ndarray:
    """Harfleri silinmiş, küçük kâğıt görüntüsü."""
    blurred = cv2.GaussianBlur(detail, (0, 0), 1.2)
    side = round(_TEXT_CLOSING_MM / MM_PER_INCH * _INK_DPI) | 1
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (side, side))
    closed = cv2.morphologyEx(
        blurred, cv2.MORPH_CLOSE, kernel, borderType=cv2.BORDER_REPLICATE
    )
    size = (
        max(4, round(detail.shape[1] * _PAPER_DPI / _INK_DPI)),
        max(4, round(detail.shape[0] * _PAPER_DPI / _INK_DPI)),
    )

    if closed.ndim == 2:
        closed = closed[..., None]

    return _resize(closed, size)


def _paper_surface(gray: np.ndarray) -> np.ndarray:
    """Resimlerin üzerini, eğimi sınırlı bir yüzeyle örter: yavaş
    koyulaşan gölge yüzeyde kalır, resim yüzeyin altında kalır."""
    # Tek tük parlak nokta yüzeyi yukarı çekmesin.
    surface = cv2.medianBlur(gray, 5)
    slope = _SHADOW_SLOPE_PER_MM * MM_PER_INCH / _PAPER_DPI
    kernel = np.ones((3, 3), np.uint8)

    for _ in range(max(gray.shape)):
        raised = np.maximum(surface, cv2.dilate(surface, kernel) - slope)

        if np.array_equal(raised, surface):
            break

        surface = raised

    return surface


def _scanner_edges(
    detail: np.ndarray,
    size: tuple[int, int],
) -> np.ndarray:
    """Kapağın veya kâğıdın dışının bıraktığı koyu, renksiz ve boş bant."""
    height, width = detail.shape[:2]
    soft = _blur(detail, 1.0)
    brightest = channel_max(soft)
    paper = float(np.percentile(brightest, 80))
    dark = (
        (brightest < paper * _EDGE_DARKNESS)
        & (brightest - channel_min(soft) < _EDGE_COLOR_DISTANCE)
    ).astype(np.uint8)
    # Kenara değen harfler değil, dolu alanlar aranır.
    solid = max(3, round(1.2 / MM_PER_INCH * _INK_DPI))
    padded = cv2.copyMakeBorder(
        dark, solid, solid, solid, solid, cv2.BORDER_REPLICATE
    )
    opened = cv2.morphologyEx(
        padded, cv2.MORPH_OPEN, np.ones((solid, solid), np.uint8)
    )[solid:-solid, solid:-solid]
    band_x = round(width * _EDGE_BAND_RATIO)
    band_y = round(height * _EDGE_BAND_RATIO)
    found = np.zeros_like(dark)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(opened)

    in_band = np.ones(dark.shape, bool)
    in_band[band_y:-band_y, band_x:-band_x] = False
    border = np.concatenate(
        (labels[0], labels[-1], labels[:, 0], labels[:, -1])
    )

    for label in np.unique(border[border > 0]):
        region = labels == label
        inside = np.count_nonzero(region & in_band)

        # Bandın içine sığmayan koyu alan, kenara taşan resimdir.
        if inside >= 0.9 * stats[
            label, cv2.CC_STAT_AREA
        ] and not _has_drawing(region):
            found[region] = 1

    if not found.any():
        return np.zeros(size, np.float32)

    grown = cv2.dilate(found, np.ones((2 * solid + 1,) * 2, np.uint8))

    return (_resize(grown.astype(np.float32), size[::-1]) > 0.1).astype(
        np.float32
    )


def _has_drawing(region: np.ndarray) -> bool:
    """Bandın içinde açık renkli yazı veya logo var mı?"""
    contours, hierarchy = cv2.findContours(
        region.astype(np.uint8), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE
    )
    smallest = _MAX_EDGE_HOLE_MM2 * (_INK_DPI / MM_PER_INCH) ** 2
    # Dört kenarı saran çerçevenin deliği sayfanın kendisidir.
    page = region.size / 4

    return any(
        parent >= 0 and smallest < cv2.contourArea(contour) < page
        for contour, (_, _, _, parent) in zip(contours, hierarchy[0])
    )


def _pictures(
    coarse: np.ndarray,
    surface: np.ndarray,
    edges: np.ndarray,
    is_nested: bool = False,
) -> np.ndarray:
    gray = channel_mean(coarse)
    dark = (gray < surface * (1 - _PICTURE_DARKNESS)) & (edges < 0.5)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(
        dark.astype(np.uint8)
    )
    smallest = _MIN_PICTURE_MM / MM_PER_INCH * _PAPER_DPI
    picture = np.zeros(gray.shape, bool)

    for label in range(1, count):
        _, _, width, height, area = stats[label]

        if min(width, height) < smallest or area < smallest**2 / 2:
            continue

        region = labels == label
        # Resmin açık bölgeleri de (gökyüzü) resme dahildir.
        whole = _hull(region)

        if not is_nested and _is_sheet(gray, whole):
            # Sayfanın kendi resimleri, kendi kâğıdına göre aranır.
            inner = _pictures(
                coarse,
                _paper_surface(np.where(whole, gray, 0)),
                np.where(whole, edges, 1),
                is_nested=True,
            )
            picture |= inner > 0.5
        elif not _is_shadow(coarse, region, whole):
            picture |= whole

    mask = picture.astype(np.uint8)

    if picture.any() and not is_nested:
        mask = cv2.dilate(mask, np.ones((3, 3), np.uint8))

    return mask.astype(np.float32)


def _hull(region: np.ndarray) -> np.ndarray:
    points = np.argwhere(region)[:, ::-1].astype(np.int32)
    filled = np.zeros(region.shape, np.uint8)

    return cv2.fillConvexPoly(filled, cv2.convexHull(points), 1) > 0


def _is_sheet(gray: np.ndarray, whole: np.ndarray) -> bool:
    return (
        whole.mean() > _MIN_SHEET_RATIO
        and float(np.median(gray[whole])) > _MIN_SHEET_LEVEL
        and _texture(gray, whole) < _SHEET_TEXTURE
    )


def _is_shadow(
    coarse: np.ndarray,
    region: np.ndarray,
    whole: np.ndarray,
) -> bool:
    longest_side = max(
        side.mean()
        for side in (region[0], region[-1], region[:, 0], region[:, -1])
    )

    if longest_side < _MIN_SHADOW_RATIO or whole.all():
        return False

    distance = _tone(coarse[whole]) - _tone(coarse[~whole])

    return (
        float(np.abs(distance).max()) < _SHADOW_COLOR_DISTANCE
        and _texture(channel_mean(coarse), whole) < _SHADOW_TEXTURE
    )


def _tone(pixels: np.ndarray) -> np.ndarray:
    """Parlaklıktan bağımsız renk."""
    color = np.median(pixels, axis=0)

    return color / max(float(color.max()), 1e-3)


def _texture(gray: np.ndarray, area: np.ndarray) -> float:
    """Alanın içindeki, parlaklığa oranlı orta ölçekli değişim."""
    inside = cv2.erode(area.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0

    if not inside.any():
        return 1.0

    change = np.abs(
        cv2.GaussianBlur(gray, (0, 0), 1.0)
        - cv2.GaussianBlur(gray, (0, 0), 4.0)
    )

    return float(np.percentile(change[inside], 75)) / max(
        float(np.median(gray[inside])), 1e-3
    )


def _fill_paper(coarse: np.ndarray, hidden: np.ndarray) -> np.ndarray:
    """Kâğıt rengi; resimlerin altında çevredeki kâğıttan doldurulur."""
    known = (hidden < 0.5).astype(np.float32)

    if known.mean() < 0.02:
        # Bütün sayfa resim: kâğıt görünmüyor, beyaz varsayılır.
        return np.ones_like(coarse)

    near = _known_average(coarse, known, 1.0)
    far = _known_average(coarse, known, 5.0 / MM_PER_INCH * _PAPER_DPI)
    # Kâğıttan uzak noktalar için sayfanın ortanca rengi.
    typical = np.median(coarse[known > 0.5], axis=0)
    paper = np.where(known[..., None] > 0.5, near, far)
    paper = np.where(np.isnan(paper), typical, paper)

    return np.clip(paper, _MIN_PAPER, 1.0)


def _known_average(
    coarse: np.ndarray,
    known: np.ndarray,
    sigma: float,
) -> np.ndarray:
    """Bilinen komşuların ağırlıklı ortalaması; komşu yoksa NaN."""
    weight = cv2.GaussianBlur(known, (0, 0), sigma)[..., None]
    total = _blur(coarse * known[..., None], sigma)

    return np.where(weight > 0.02, total / np.maximum(weight, 1e-6), np.nan)


def _blur(pixels: np.ndarray, sigma: float) -> np.ndarray:
    blurred = cv2.GaussianBlur(pixels, (0, 0), sigma)

    return blurred[..., None] if blurred.ndim == 2 else blurred


def _ink_level(level: np.ndarray, usable: np.ndarray) -> float:
    ink = level[usable & (level < 1 - _INK_DARKNESS / 2)]

    if ink.size < 50:
        return 0.0

    return float(np.percentile(ink, 10))


def _has_color(normalized: np.ndarray, ignored: np.ndarray) -> bool:
    if normalized.shape[2] == 1:
        return False

    softened = cv2.GaussianBlur(normalized, (0, 0), 1.0)
    distance = channel_max(softened) - channel_min(softened)
    distance[ignored] = 0

    return bool(
        (distance > _COLOR_DISTANCE).mean() > _COLOR_RATIO
        or (distance > _WEAK_COLOR_DISTANCE).mean() > _WEAK_COLOR_RATIO
    )


def _paper_noise(
    pixels: np.ndarray,
    dpi: tuple[float, float],
    paper_level: float,
) -> float:
    """Kâğıttaki piksel oynamaları; en sakin blokların ortancası."""
    gray = pixels if pixels.ndim == 2 else pixels[..., 1]
    height, width = gray.shape
    block = max(8, round(min(dpi) / 25))
    rows, columns = height // block, width // block

    if rows < 4 or columns < 4:
        return 0.0

    # Büyük sayfada satır örneklemesi yeterlidir.
    step = max(1, rows // 60)
    sample = np.concatenate(
        [
            gray[row * block : (row + 1) * block, : columns * block]
            for row in range(0, rows, step)
        ]
    ).astype(np.float32)
    blocks = sample.reshape(-1, block, columns, block).swapaxes(1, 2)
    flat = blocks.reshape(-1, block * block)
    means, deviations = flat.mean(axis=1), flat.std(axis=1)
    paper = deviations[means > paper_level * 255 * 0.85]

    if paper.size < 20:
        return 0.0

    return float(np.percentile(paper, 30)) / 255


def _content_hull(ink: np.ndarray) -> np.ndarray | None:
    """Tek tük lekeleri saymadan içeriği saran çokgen."""
    joined = cv2.morphologyEx(
        ink.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)
    )
    _, labels, stats, _ = cv2.connectedComponentsWithStats(joined)
    is_content = stats[:, cv2.CC_STAT_AREA] > _MIN_CONTENT_PIXELS
    is_content[0] = False
    points = cv2.findNonZero(is_content[labels].astype(np.uint8))

    if points is None:
        return None

    height, width = ink.shape

    return (cv2.convexHull(points)[:, 0] + 0.5) / (width, height)


def _skew_correction(ink: np.ndarray) -> float:
    rows, columns = np.nonzero(ink)

    if len(rows) < _MIN_SKEW_POINTS:
        return 0.0

    if len(rows) > _MAX_SKEW_POINTS:
        step = len(rows) / _MAX_SKEW_POINTS
        chosen = (np.arange(_MAX_SKEW_POINTS) * step).astype(np.int64)
        rows, columns = rows[chosen], columns[chosen]

    best_angle, best_confidence = 0.0, 0.0

    # Yan duran metinde satırlar sütun yönündedir.
    for along, across, sign in ((columns, rows, 1), (rows, columns, -1)):
        angle, confidence = _line_angle(
            along.astype(np.float32), across.astype(np.float32)
        )

        if confidence > best_confidence:
            best_angle, best_confidence = sign * angle, confidence

    if best_confidence < _MIN_SKEW_CONFIDENCE or abs(best_angle) < _MIN_SKEW:
        return 0.0

    return round(best_angle, 2)


def _line_angle(
    along: np.ndarray,
    across: np.ndarray,
) -> tuple[float, float]:
    """Satırların eğimi (derece, aşağı doğru artı) ve güven."""
    coarse = np.arange(
        -MAX_SKEW_ANGLE, MAX_SKEW_ANGLE + _COARSE_STEP / 2, _COARSE_STEP
    )
    scores = np.array([_line_score(along, across, a) for a in coarse])
    index = int(scores.argmax())

    # Arama sınırındaki tepe, gerçek bir tepe değildir.
    if index in (0, len(coarse) - 1):
        return 0.0, 0.0

    fine = np.arange(
        coarse[index] - _COARSE_STEP,
        coarse[index] + _COARSE_STEP + _FINE_STEP / 2,
        _FINE_STEP,
    )
    fine_scores = np.array([_line_score(along, across, a) for a in fine])
    best = int(fine_scores.argmax())
    typical = float(np.median(scores))

    if typical <= 0:
        return 0.0, 0.0

    return float(fine[best]), float(fine_scores[best]) / typical


def _line_score(along: np.ndarray, across: np.ndarray, angle: float) -> float:
    """Doğru açıda satır ve satır arası keskin ayrılır."""
    offsets = across - along * math.tan(math.radians(angle))
    counts = np.bincount((offsets - offsets.min()).astype(np.int64))
    counts = counts.astype(np.float64)

    return float(np.square(np.diff(counts)).sum())
