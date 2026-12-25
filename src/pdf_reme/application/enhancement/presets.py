"""Hazır profillerin değerleri. AUTO sayfaya göre belirlendiği için
burada yoktur (bkz. `analysis.recommended_adjustments`)."""

from pdf_reme.application.enhancement.options import (
    ColorMode,
    EnhancementProfile,
    ImageAdjustments,
)

PROFILE_ADJUSTMENTS = {
    EnhancementProfile.TEXT: ImageAdjustments(
        color_mode=ColorMode.GRAYSCALE,
        background=90,
        denoise=25,
        sharpness=45,
        contrast=45,
    ),
    EnhancementProfile.BLACK_WHITE: ImageAdjustments(
        color_mode=ColorMode.BLACK_WHITE,
        background=100,
        denoise=30,
    ),
    EnhancementProfile.FADED: ImageAdjustments(
        background=95,
        denoise=45,
        sharpness=35,
        contrast=75,
    ),
    EnhancementProfile.COLOR: ImageAdjustments(
        background=60,
        denoise=15,
        sharpness=30,
        contrast=10,
    ),
}
