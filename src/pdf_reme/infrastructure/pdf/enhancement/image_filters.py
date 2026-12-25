"""Tarama görüntüsüne uygulanan düzeltmeler."""

from dataclasses import dataclass

import cv2
import numpy as np

from pdf_reme.application.enhancement.options import (
    MAX_LEVEL,
    ColorMode,
    ImageAdjustments,
    ThresholdMode,
)
from pdf_reme.infrastructure.pdf.enhancement.scan_analyzer import (
    MM_PER_INCH,
    ScanMeasurements,
    channel_min,
)

_WHITE = 255
# Kontrastın, mürekkebi siyaha yaklaştırma hızı ve ulaşılan koyuluk.
_INK_PULL = 1.3
_BLACK_INK = 0.08
_MAX_BLACK_POINT = 0.8
# Düşük çözünürlükte keskinleştirmenin azaldığı pay.
_COARSE_SOFTENING = 0.6
# Bu kadar satır bir arada işlenir: ara sonuçlar belleği katlamasın.
_BAND_PIXELS = 4_000_000


@dataclass(frozen=True)
class FilteredImage:
    """Gri veya RGB pikseller; `is_bilevel` ise yalnızca 0 ve 255."""

    pixels: np.ndarray
    is_bilevel: bool


def apply_adjustments(
    pixels: np.ndarray,
    measured: ScanMeasurements,
    adjustments: ImageAdjustments,
    dpi: tuple[float, float],
    clean_edges: bool,
) -> FilteredImage:
    dots_per_mm = min(dpi) / MM_PER_INCH

    if measured.summary.is_bilevel:
        # Yalnızca siyah-beyaz piksel var: ton ayarlarının karşılığı yok.
        ink = pixels < _WHITE // 2

        if clean_edges:
            ink &= _upscale(measured.edges, ink.shape) < 0.5

        return _bilevel(_despeckle(ink, adjustments.denoise, dots_per_mm))

    if pixels.ndim == 3 and adjustments.color_mode != ColorMode.ORIGINAL:
        pixels = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)

    is_black_white = adjustments.color_mode == ColorMode.BLACK_WHITE

    if adjustments.denoise:
        pixels = _smooth(pixels, measured, adjustments.denoise, dots_per_mm)

    # Siyah-beyazda gölge, eşikte siyah lekeye dönüşür.
    background = (
        MAX_LEVEL
        if is_black_white
        and adjustments.threshold_mode == ThresholdMode.ADAPTIVE
        else adjustments.background
    )
    pixels = _clean_paper(pixels, measured, background, clean_edges)

    # Siyah-beyazda koyuluğu eşik belirler.
    if not is_black_white:
        pixels = _apply_tone(pixels, measured, adjustments, background)

    if adjustments.sharpness:
        # Kaba taramada keskinleştirme harfi değil JPEG karelerini belirtir.
        softening = 1 - _COARSE_SOFTENING * (1 - measured.summary.detail)
        pixels = _sharpen(
            pixels, adjustments.sharpness * softening, dots_per_mm
        )

    if is_black_white:
        if adjustments.threshold_mode == ThresholdMode.MANUAL:
            ink = pixels < adjustments.threshold
        else:
            ink = _adaptive_ink(pixels, measured, dots_per_mm)

        return _bilevel(_despeckle(ink, adjustments.denoise, dots_per_mm))

    if adjustments.denoise:
        pixels = _erase_specks(pixels, adjustments.denoise, dots_per_mm)

    return FilteredImage(pixels, False)


def paper_color(measured: ScanMeasurements, background: int) -> np.ndarray:
    """Düzeltilmiş görüntüde kâğıdın rengi (0-255)."""
    paper = np.median(
        measured.paper.reshape(-1, measured.paper.shape[2]), axis=0
    )
    strength = background / MAX_LEVEL

    return _WHITE * (paper * (1 - strength) + strength)


def _smooth(
    pixels: np.ndarray,
    measured: ScanMeasurements,
    level: int,
    dots_per_mm: float,
) -> np.ndarray:
    """Kenarları koruyan yumuşatma; gücü ölçülen gürültüyle sınırlıdır."""
    strength = level / MAX_LEVEL
    noise = measured.summary.noise * _WHITE
    sigma = strength * min(60.0, 6 + 5 * noise)
    # Pencere harf çizgisinden geniş olursa küçük yazı birbirine karışır.
    if dots_per_mm < 6:
        diameter = 3
    elif dots_per_mm < 16:
        diameter = 5
    else:
        diameter = 7

    return cv2.bilateralFilter(pixels, diameter, sigma, diameter / 3)


def _clean_paper(
    pixels: np.ndarray,
    measured: ScanMeasurements,
    level: int,
    clean_edges: bool,
) -> np.ndarray:
    """Pikselleri kâğıdın rengine bölerek gölge ve sararmayı giderir."""
    if not level and not (clean_edges and measured.edges.any()):
        return pixels

    strength = level / MAX_LEVEL
    paper = measured.paper

    if pixels.ndim == 2:
        paper = paper.mean(axis=2, keepdims=True)

    # Resimlerde yalnızca kâğıdın genel tonu düzeltilir, beyaza çekilmez.
    noise = measured.summary.noise / max(0.3, measured.summary.paper_level)
    clip = strength * min(0.16, 0.03 + 2.5 * noise) * measured.summary.detail
    picture = cv2.GaussianBlur(measured.picture, (0, 0), 1.0)[..., None]
    target = 1 / (1 - clip * (1 - picture))
    gain = (1 - strength) + strength * target / paper
    edges = measured.edges if clean_edges else None
    fill = paper_color(measured, level)

    if pixels.ndim == 2:
        fill = fill.mean(keepdims=True)

    result = np.empty_like(pixels)
    height, width = pixels.shape[:2]

    for top, bottom in _bands(height, width):
        band = pixels[top:bottom].astype(np.float32)
        band *= _slice_map(gain, top, bottom, height, width).reshape(
            band.shape
        )

        if edges is not None and edges.any():
            mask = _slice_map(
                edges[..., None], top, bottom, height, width
            ).reshape(*band.shape[:2], 1)
            shaped = band.reshape(*band.shape[:2], -1)
            band = (shaped * (1 - mask) + fill * mask).reshape(band.shape)

        result[top:bottom] = np.minimum(band, _WHITE).astype(np.uint8)

    return result


def _bands(height: int, width: int):
    rows = max(64, _BAND_PIXELS // width)

    for top in range(0, height, rows):
        yield top, min(height, top + rows)


def _slice_map(
    values: np.ndarray,
    top: int,
    bottom: int,
    height: int,
    width: int,
) -> np.ndarray:
    """Küçük haritanın, görüntünün [top, bottom) satırlarına büyütülmüş
    kısmı; bant sınırlarında kesintisizdir."""
    small_height, small_width = values.shape[:2]
    columns = (np.arange(width, dtype=np.float32) + 0.5) * (
        small_width / width
    ) - 0.5
    rows = (np.arange(top, bottom, dtype=np.float32) + 0.5) * (
        small_height / height
    ) - 0.5
    wide = cv2.remap(
        values.astype(np.float32),
        np.tile(columns, (small_height, 1)),
        np.tile(
            np.arange(small_height, dtype=np.float32)[:, None], (1, width)
        ),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    ).reshape(small_height, -1)
    rows = np.clip(rows, 0, small_height - 1)
    upper = np.minimum(rows.astype(np.int64), small_height - 2)
    share = (rows - upper)[:, None].astype(np.float32)

    return wide[upper] * (1 - share) + wide[upper + 1] * share


def _apply_tone(
    pixels: np.ndarray,
    measured: ScanMeasurements,
    adjustments: ImageAdjustments,
    background: int,
) -> np.ndarray:
    if not adjustments.contrast and not adjustments.brightness:
        return pixels

    paper = float(paper_color(measured, background).mean()) / _WHITE
    detail = measured.summary.detail
    text = _tone_curve(adjustments, measured.ink, paper, detail)

    if not (measured.picture > 0.5).any():
        return cv2.LUT(pixels, text)

    # Mürekkebi siyaha çeken eğri fotoğrafın gölgelerini boğar.
    picture = _tone_curve(adjustments, 0.0, paper, detail)
    mask = _upscale(
        cv2.GaussianBlur(measured.picture, (0, 0), 1.0), pixels.shape[:2]
    )

    if pixels.ndim == 3:
        mask = cv2.merge([mask] * 3)

    toned = cv2.LUT(pixels, text).astype(np.float32)
    toned += (cv2.LUT(pixels, picture).astype(np.float32) - toned) * mask

    return toned.astype(np.uint8)


def _tone_curve(
    adjustments: ImageAdjustments,
    ink: float,
    paper: float,
    detail: float,
) -> np.ndarray:
    """`ink`, mürekkebin kâğıda oranla parlaklığıdır (0 siyah)."""
    values = np.arange(256, dtype=np.float32) / _WHITE
    contrast = adjustments.contrast / MAX_LEVEL

    if contrast > 0:
        # Mürekkep siyaha doğru çekilirken kâğıdın tonu yerinde kalır.
        wanted = ink - min(1.0, _INK_PULL * contrast) * max(
            0.0, ink - _BLACK_INK
        )
        black = min(_MAX_BLACK_POINT, (ink - wanted) / (1 - wanted))
        stretched = (values - paper * black) / (1 - black)
        values = np.where(values < paper, np.maximum(stretched, 0), values)
        # Açık tonları daha da açan eğri, kaba taramada ince çizgiyi siler.
        curve = values * values * (3 - 2 * values)
        values += 0.6 * contrast * detail * (curve - values)
    elif contrast < 0:
        values = 0.5 + (values - 0.5) * (1 + 0.7 * contrast)

    if adjustments.brightness:
        values = values ** (2.0 ** (-1.2 * adjustments.brightness / MAX_LEVEL))

    return np.clip(np.rint(values * _WHITE), 0, _WHITE).astype(np.uint8)


def _sharpen(
    pixels: np.ndarray,
    level: float,
    dots_per_mm: float,
) -> np.ndarray:
    sigma = float(np.clip(dots_per_mm / 11.8, 0.7, 2.0))
    amount = 1.6 * level / MAX_LEVEL
    result = np.empty_like(pixels)
    margin = 8

    for top, bottom in _bands(*pixels.shape[:2]):
        start = max(0, top - margin)
        part = pixels[start : bottom + margin]
        sharp = cv2.addWeighted(
            part,
            1 + amount,
            cv2.GaussianBlur(part, (0, 0), sigma),
            -amount,
            0,
        )
        result[top:bottom] = sharp[top - start : bottom - start]

    return result


def _adaptive_ink(
    pixels: np.ndarray,
    measured: ScanMeasurements,
    dots_per_mm: float,
) -> np.ndarray:
    """Eşik, çevredeki en koyu mürekkep ile kâğıdın arasındadır: soluk
    satır ile koyu başlık aynı sayfada okunur kalır."""
    height, width = pixels.shape
    scale = min(1.0, 6 / dots_per_mm)
    small = cv2.resize(
        pixels,
        (max(4, round(width * scale)), max(4, round(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    # Tek başına duran lekeler çevrenin mürekkebi sayılmaz.
    small = cv2.medianBlur(small, 3).astype(np.float32)
    window = np.ones((43, 43), np.uint8)
    darkest = cv2.GaussianBlur(cv2.erode(small, window), (0, 0), 12)
    noise = measured.summary.noise * _WHITE
    typical = 0.3 * _WHITE * (1 - measured.ink)
    depth = np.maximum(_WHITE - darkest, max(45 + 4 * noise, typical))
    threshold = _WHITE - 0.36 * depth
    result = np.empty(pixels.shape, bool)

    for top, bottom in _bands(height, width):
        result[top:bottom] = pixels[top:bottom] < _slice_map(
            threshold[..., None], top, bottom, height, width
        )

    return result


def _erase_specks(
    pixels: np.ndarray,
    level: int,
    dots_per_mm: float,
) -> np.ndarray:
    gray = pixels if pixels.ndim == 2 else channel_min(pixels)
    ink = gray < 200
    specks = ink & ~_despeckle(ink, level, dots_per_mm)

    if not specks.any():
        return pixels

    # Lekenin yumuşak kenarı da silinir.
    area = cv2.dilate(specks.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    result = pixels.copy()
    result[area] = _WHITE if pixels.ndim == 2 else (_WHITE,) * 3

    return result


def _despeckle(
    ink: np.ndarray,
    level: int,
    dots_per_mm: float,
) -> np.ndarray:
    """Yakınında yazı olmayan küçük lekeleri siler; nokta, virgül ve
    aksanlar harfe yakın oldukları için kalır."""
    if not level:
        return ink

    # Bir piksel, lekenin tarama ve JPEG ile yayılan kenarıdır.
    side = 1 + dots_per_mm * (0.1 + 0.25 * level / MAX_LEVEL)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(
        ink.astype(np.uint8), connectivity=8
    )
    areas = stats[:, cv2.CC_STAT_AREA]
    extent = np.maximum(
        stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]
    )
    small = (areas <= side * side) & (extent <= 2.5 * side)
    small[0] = False

    if not small.any():
        return ink

    solid = ink & ~small[labels]
    reach = max(1, round(1.0 * dots_per_mm))
    # Uzaklık dönüşümü, büyük pencereli genişletmeden hızlıdır.
    distance = cv2.distanceTransform(
        (~solid).astype(np.uint8), cv2.DIST_L2, 3
    )

    return solid | (ink & (distance <= reach))


def _bilevel(ink: np.ndarray) -> FilteredImage:
    return FilteredImage(
        np.where(ink, np.uint8(0), np.uint8(_WHITE)), True
    )


def _upscale(values: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    return cv2.resize(
        values.astype(np.float32),
        shape[::-1],
        interpolation=cv2.INTER_LINEAR,
    )
