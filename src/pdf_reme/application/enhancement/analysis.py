"""Taranmış sayfanın ölçümleri ve otomatik ayarların bunlardan seçimi."""

from dataclasses import dataclass

from pdf_reme.application.enhancement.options import (
    MAX_LEVEL,
    ColorMode,
    ImageAdjustments,
)


@dataclass(frozen=True)
class ScanPageAnalysis:
    """Parlaklıklar 0 (siyah) ile 1 (beyaz) arasındadır."""

    # Yalnızca siyah ve beyaz pikselden oluşan tarama.
    is_bilevel: bool
    # Kâğıdın sararması dışında gerçek renk içeriyor.
    has_color: bool
    paper_level: float
    ink_level: float
    # Kâğıt parlaklığının sayfa içindeki değişimi: gölge, kıvrım.
    unevenness: float
    # Kâğıdın gri olmayan tonu: sararma.
    paper_tint: float
    # Kâğıttaki rastgele değişimin standart sapması.
    noise: float
    # Fotoğraf, harita, renkli kutu gibi alanların sayfaya oranı.
    picture_ratio: float
    # Eğikliği gidermek için gereken, saat yönünün tersine derece.
    skew_correction: float
    dpi: float


# Temiz bir taramada kâğıt ile mürekkebin değerleri; ötesi düzeltilir.
_CLEAN_PAPER = 0.97
_CLEAN_UNEVENNESS = 0.03
_CLEAN_TINT = 0.02
_CLEAN_NOISE = 0.008
_GOOD_INK = 0.25
_FADED_INK = 0.62
# Bunun altında bir harf çizgisi bir iki pikseldir; ara tonlar atılınca
# kopar.
_MIN_BLACK_WHITE_DPI = 150


def recommended_adjustments(analysis: ScanPageAnalysis) -> ImageAdjustments:
    """Yalnızca ölçülen kusur kadar düzeltme: temiz sayfa neredeyse
    değişmez, resim ağırlıklı sayfada ton ayarları yumuşatılır."""
    if analysis.is_bilevel:
        return ImageAdjustments(
            color_mode=ColorMode.BLACK_WHITE,
            denoise=30,
        )

    faded = (analysis.ink_level - _GOOD_INK) / (_FADED_INK - _GOOD_INK)
    defects = (
        # Soluk yazı koyulaşırken kâğıttaki kusurlar da belirginleşir.
        faded,
        (_CLEAN_PAPER - analysis.paper_level) * 4,
        (analysis.unevenness - _CLEAN_UNEVENNESS) * 6,
        (analysis.paper_tint - _CLEAN_TINT) * 8,
        (analysis.noise - _CLEAN_NOISE) * 25,
    )
    background = _level(30 + 70 * max(defects))
    # Resim çoğaldıkça ton değişikliği fotoğrafı bozar.
    text_share = 1 - min(1.0, analysis.picture_ratio * 1.5)

    return ImageAdjustments(
        color_mode=(
            ColorMode.ORIGINAL if analysis.has_color else ColorMode.GRAYSCALE
        ),
        background=round(background * (0.5 + 0.5 * text_share)),
        denoise=_level((analysis.noise - _CLEAN_NOISE) * 2500),
        sharpness=round(20 + 20 * text_share),
        contrast=round(_level(15 + 70 * faded) * text_share),
    )


def is_too_coarse(
    analysis: ScanPageAnalysis,
    adjustments: ImageAdjustments,
) -> bool:
    return (
        adjustments.color_mode == ColorMode.BLACK_WHITE
        and not analysis.is_bilevel
        and analysis.dpi < _MIN_BLACK_WHITE_DPI
    )


def _level(value: float) -> int:
    return round(max(0.0, min(float(MAX_LEVEL), value)))
