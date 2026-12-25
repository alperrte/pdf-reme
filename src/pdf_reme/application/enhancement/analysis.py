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
    # Kâğıt renginin en parlak kanalı. Baskı zemininde beyaza yakındır,
    # sararmış kâğıtta o da koyulaşmıştır.
    paper_peak: float
    # Kâğıdın gri olmayan tonu: sararma.
    paper_tint: float
    # Kâğıttaki rastgele değişimin standart sapması.
    noise: float
    # Fotoğraf, harita, renkli kutu gibi alanların sayfaya oranı.
    picture_ratio: float
    # Eğikliği gidermek için gereken, saat yönünün tersine derece.
    skew_correction: float
    dpi: float

    @property
    def detail(self) -> float:
        """Harf çizgisinin ara tonlardan bağımsızlığı: 0 iken çizgi, atılırsa
        harfin kopacağı bir iki yarı koyu pikselden oluşur."""
        spread = (self.dpi - _COARSE_DPI) / (_FINE_DPI - _COARSE_DPI)

        return max(0.0, min(1.0, spread))

    @property
    def has_printed_background(self) -> bool:
        """Zemin rengi eskimeden değil, belgenin tasarımından geliyor."""
        return (
            self.paper_tint >= _MIN_PRINTED_TINT
            and self.paper_peak >= _MIN_PRINTED_PEAK
            and self.noise <= _MAX_PRINTED_NOISE
        )


# Ölçülen 170 sayfada tasarım zeminlerinin tepesi en az 0,95 ve gürültüsü
# en çok 0,004; sararmış kâğıtlarınki en çok 0,90 ve en az 0,007.
_MIN_PRINTED_TINT = 0.04
_MIN_PRINTED_PEAK = 0.93
_MAX_PRINTED_NOISE = 0.0055
# Temiz bir taramada kâğıt ile mürekkebin değerleri; ötesi düzeltilir.
_CLEAN_PAPER = 0.97
_CLEAN_UNEVENNESS = 0.03
_CLEAN_TINT = 0.02
_CLEAN_NOISE = 0.008
_GOOD_INK = 0.25
_FADED_INK = 0.62
# Bunun altında bir harf çizgisi bir iki pikseldir; ara tonlar atılınca
# kopar.
_COARSE_DPI = 150
# Bundan sonra çizginin ortası tam koyudur.
_FINE_DPI = 200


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
    background = (
        0
        if analysis.has_printed_background
        else _level(30 + 70 * max(defects))
    )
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
        and analysis.dpi < _COARSE_DPI
    )


def _level(value: float) -> int:
    return round(max(0.0, min(float(MAX_LEVEL), value)))
