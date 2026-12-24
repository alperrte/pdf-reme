from dataclasses import replace

import pytest

from pdf_reme.application.compression.options import (
    CompressionProfile,
    PdfCompressionOptions,
)
from pdf_reme.application.compression.presets import (
    get_preset_options,
    raster_options,
)


@pytest.mark.parametrize(
    (
        "profile",
        "min_dpi",
        "max_dpi",
        "quality",
    ),
    [
        (
            CompressionProfile.LIGHT,
            150,
            220,
            85,
        ),
        (
            CompressionProfile.BALANCED,
            96,
            144,
            72,
        ),
        (
            CompressionProfile.STRONG,
            72,
            100,
            52,
        ),
    ],
)
def test_preset_values(
    profile,
    min_dpi,
    max_dpi,
    quality,
):
    options = get_preset_options(profile)

    assert options.profile == profile
    assert options.min_dpi == min_dpi
    assert options.max_dpi == max_dpi
    assert options.image_quality == quality
    assert options.target_size_bytes is None
    assert options.allow_raster_fallback is False


def test_custom_profile_has_no_fixed_preset():
    with pytest.raises(
        ValueError,
        match="Custom profil",
    ):
        get_preset_options(
            CompressionProfile.CUSTOM
        )


def test_raster_keeps_text_readable_with_higher_settings():
    options = replace(
        get_preset_options(CompressionProfile.STRONG),
        target_size_bytes=1000,
        allow_raster_fallback=True,
    )

    raster = raster_options(options)

    assert raster.max_dpi > options.max_dpi
    assert raster.image_quality > options.image_quality
    assert raster.target_size_bytes == 1000
    assert raster.allow_raster_fallback


def test_raster_uses_the_values_entered_by_the_user():
    options = PdfCompressionOptions(CompressionProfile.CUSTOM, 50, 90, 40)

    assert raster_options(options) == options
