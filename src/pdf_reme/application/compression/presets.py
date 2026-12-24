from dataclasses import replace

from pdf_reme.application.compression.options import (
    CompressionProfile,
    PdfCompressionOptions,
)

# Hedef boyut aramasının inebileceği en düşük görsel kaliteleri.
LIGHT_QUALITY_FLOOR = 75
BALANCED_QUALITY_FLOOR = 60
STRONG_QUALITY_FLOOR = 45

_QUALITY_FLOORS = {
    CompressionProfile.LIGHT: LIGHT_QUALITY_FLOOR,
    CompressionProfile.BALANCED: BALANCED_QUALITY_FLOOR,
    CompressionProfile.STRONG: STRONG_QUALITY_FLOOR,
}
_PRESETS = {
    CompressionProfile.LIGHT: PdfCompressionOptions(
        profile=CompressionProfile.LIGHT,
        min_dpi=150,
        max_dpi=220,
        image_quality=85,
        allow_raster_fallback=False,
    ),
    CompressionProfile.BALANCED: PdfCompressionOptions(
        profile=CompressionProfile.BALANCED,
        min_dpi=96,
        max_dpi=144,
        image_quality=72,
        allow_raster_fallback=False,
    ),
    CompressionProfile.STRONG: PdfCompressionOptions(
        profile=CompressionProfile.STRONG,
        min_dpi=72,
        max_dpi=100,
        image_quality=52,
        allow_raster_fallback=False,
    ),
}

# Görüntüye çevrilen sayfada metin de görseldir; okunur kalması için
# görsellerden yüksek değerler ister: (en az DPI, en çok DPI, kalite).
_RASTER_SETTINGS = {
    CompressionProfile.LIGHT: (200, 300, 88),
    CompressionProfile.BALANCED: (120, 200, 78),
    CompressionProfile.STRONG: (72, 150, 60),
}


def get_preset_options(
    profile: CompressionProfile,
) -> PdfCompressionOptions:
    if profile == CompressionProfile.CUSTOM:
        raise ValueError(
            "Custom profil için ayarlar kullanıcı tarafından verilmelidir."
        )

    try:
        return _PRESETS[profile]
    except KeyError as exc:
        raise ValueError(
            f"Desteklenmeyen sıkıştırma profili: {profile}"
        ) from exc


def raster_options(
    options: PdfCompressionOptions,
) -> PdfCompressionOptions:
    """Sayfaları görüntüye çevirirken kullanılacak ayarlar. Custom'da
    girilen değerler değişmez."""
    if options.profile not in _RASTER_SETTINGS:
        return options

    min_dpi, max_dpi, image_quality = _RASTER_SETTINGS[options.profile]

    return replace(
        options,
        min_dpi=min_dpi,
        max_dpi=max_dpi,
        image_quality=image_quality,
    )


def quality_floor(
    options: PdfCompressionOptions,
) -> int:
    """Custom'da girilen kalite tabandır. Taban, girilen kaliteyi
    hiçbir profilde yükseltmez."""
    return min(
        options.image_quality,
        _QUALITY_FLOORS.get(options.profile, options.image_quality),
    )
