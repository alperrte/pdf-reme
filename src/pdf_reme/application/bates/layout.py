"""Numaranın sayfadaki yeri. Ölçüler punto, başlangıç noktası dik duran
sayfanın sol alt köşesidir."""

from dataclasses import dataclass

from pdf_reme.application.bates.options import BatesStyle

POINTS_PER_MM = 72 / 25.4
# Arka plan kutusunun yazıdan taşması, yazı boyutuna oranla.
_PADDING_RATIO = 0.25
# Yazı boyutu, kısa kenarı A4'ünki kadar olan sayfaya göre seçilir.
_REFERENCE_SIDE = 210 * POINTS_PER_MM


@dataclass(frozen=True)
class TextMetrics:
    """Yazı boyutu 1 punto iken ölçüler."""

    width: float
    ascent: float
    # Taban çizgisinin altında kalan pay; artı değer.
    descent: float


@dataclass(frozen=True)
class Placement:
    # Arka plan varsa kutusu, yoksa yazının kapladığı alan.
    left: float
    bottom: float
    width: float
    height: float
    text_left: float
    baseline: float
    font_size: float


def place_text(
    page_width: float,
    page_height: float,
    metrics: TextMetrics,
    style: BatesStyle,
) -> Placement:
    """Kenar boşluğu sayfaya sığmıyorsa numara sayfanın içine çekilir,
    sayfadan genişse yazı küçültülür."""
    scale = (
        max(1.0, min(page_width, page_height) / _REFERENCE_SIDE)
        if style.scale_with_page
        else 1.0
    )
    padding = _PADDING_RATIO if style.background is not None else 0
    unit_width = metrics.width + 2 * padding
    unit_height = metrics.ascent + metrics.descent + 2 * padding
    size = min(
        style.font_size * scale,
        page_width / unit_width,
        page_height / unit_height,
    )
    width, height = unit_width * size, unit_height * size
    vertical, horizontal = style.position.value.split("_")
    left = _offset(
        page_width - width,
        style.margin_x_mm * POINTS_PER_MM * scale,
        {"left": 0, "center": 0.5, "right": 1}[horizontal],
    )
    bottom = _offset(
        page_height - height,
        style.margin_y_mm * POINTS_PER_MM * scale,
        {"bottom": 0, "middle": 0.5, "top": 1}[vertical],
    )

    return Placement(
        left,
        bottom,
        width,
        height,
        left + padding * size,
        bottom + (padding + metrics.descent) * size,
        size,
    )


def _offset(free: float, margin: float, side: float) -> float:
    """`side`: 0 başlangıç kenarı, 0,5 orta, 1 bitiş kenarı."""
    if side == 0.5:
        return free / 2

    offset = margin if side == 0 else free - margin

    return min(max(offset, 0), max(free, 0))
