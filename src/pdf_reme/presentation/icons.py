import qtawesome

# Arayüzün kullandığı ikon aileleri (qtawesome önekleri).
ICON_FONT_PREFIXES = ("fa5", "fa5s")


def use_only_app_icon_fonts() -> None:
    """qtawesome ilk ikonda bütün ailelerini yükler; kullanılmayanlar açılışı
    saniyelerce geciktirir. İlk ikondan önce çağrılmalıdır."""
    qtawesome._BUNDLED_FONTS = tuple(
        font
        for font in qtawesome._BUNDLED_FONTS
        if font[0] in ICON_FONT_PREFIXES
    )
