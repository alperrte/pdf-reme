import qtawesome as qta
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import QApplication

LIGHT_THEME = "light"
DARK_THEME = "dark"

DEFAULT_THEME = LIGHT_THEME

_DISABLED_ICON_OPACITY = 0.35
_ON_ACCENT_COLOR = "#FFFFFF"

# Bu tokenlar app.qss içindeki [theme="dark"] bloğuyla elle senkron
# tutulur — QSS, Python sabitlerini okuyamadığı için tek kaynak
# burasıdır ama QSS'e otomatik yansımaz.
THEMES: dict[str, dict[str, str | dict[str, str]]] = {
    LIGHT_THEME: {
        "window_bg": "#F6F8FC",
        "surface": "#FFFFFF",
        "sidebar_bg": "#FFFFFF",
        "sidebar_icon": "#33415C",
        "sidebar_theme_icon": "#33415C",
        "text": "#172033",
        "muted_text": "#526079",
        "border": "#D9E1ED",
        "icon_neutral": "#455471",
        "accent_primary": "#1D4FE0",
        "accents": {
            "red": "#B42318",
            "blue": "#1D4FE0",
            "green": "#15803D",
            "warning": "#B8461B",
        },
    },
    DARK_THEME: {
        "window_bg": "#10141F",
        "surface": "#171D2C",
        "sidebar_bg": "#0A1226",
        "sidebar_icon": "#C7D2E8",
        "sidebar_theme_icon": "#93C5FD",
        "text": "#E6EAF2",
        "muted_text": "#A3ADC0",
        "border": "#232B3D",
        "icon_neutral": "#A3ADC0",
        "accent_primary": "#2563EB",
        "accents": {
            "red": "#F28B82",
            "blue": "#7FADFB",
            "green": "#4ADE80",
            "warning": "#FDBA8C",
        },
    },
}


class ThemeManager(QObject):
    theme_changed = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)

        # Başlangıç değeri kalıcı "başlangıç varsayılanı"ndan okunur (bkz.
        # app_settings.startup_theme); döngüsel içe aktarmadan kaçınmak için
        # burada, kullanım anında (fonksiyon içinde) içe aktarılır --
        # app_settings.py da geçerlilik denetimi için bu modülü içe aktarır.
        from pdf_reme.presentation import app_settings

        self._current_theme = app_settings.startup_theme()

    @property
    def current_theme(self) -> str:
        return self._current_theme

    @property
    def is_dark(self) -> bool:
        return self._current_theme == DARK_THEME

    def set_theme(
        self,
        theme: str,
    ) -> None:
        """Yalnızca bu çalışma zamanı örneğini değiştirir (kenar çubuğu
        anlık geçişi); kalıcı başlangıç varsayılanını ETKİLEMEZ -- onu
        değiştirmek için `app_settings.set_startup_theme` kullanılır
        (bkz. `settings_page.py::_on_theme_chosen`)."""

        if theme not in THEMES:
            return

        if theme == self._current_theme:
            return

        self._current_theme = theme

        self.theme_changed.emit(
            theme
        )

    def toggle_theme(self) -> None:
        other = (
            DARK_THEME
            if self._current_theme == LIGHT_THEME
            else LIGHT_THEME
        )

        self.set_theme(
            other
        )

    def tokens(self) -> dict[str, str | dict[str, str]]:
        return THEMES[self._current_theme]

    def icon_color(self) -> str:
        return str(
            self.tokens()["icon_neutral"]
        )

    def control_icon(self, name: str, accent: str | None = None) -> QIcon:
        """Düğme simgesi; düğme kapalıyken soluk çizilir."""
        color = QColor(
            self.accent_hex(accent) if accent else self.icon_color()
        )
        disabled = QColor(color)
        disabled.setAlphaF(_DISABLED_ICON_OPACITY)

        return qta.icon(name, color=color, color_disabled=disabled)

    @staticmethod
    def primary_icon(name: str) -> QIcon:
        """Dolgulu ana düğmenin simgesi; yazısı gibi hep beyazdır."""
        return qta.icon(
            name, color=_ON_ACCENT_COLOR, color_disabled=_ON_ACCENT_COLOR
        )

    def accent_hex(
        self,
        token: str,
    ) -> str:
        accents = self.tokens()["accents"]

        return accents.get(
            token,
            accents["blue"],
        )

    def sidebar_icon(self, name: str) -> QIcon:
        """Kenar çubuğunun simgesi; seçili öğede yazısı gibi beyazdır."""
        color = str(self.tokens()["sidebar_icon"])

        # Belirtilmezse qtawesome odaktaki öğeye de color_on'u verir.
        return qta.icon(
            name,
            color=color,
            color_on=_ON_ACCENT_COLOR,
            color_off_active=color,
            color_off_selected=color,
        )

    def apply_palette(
        self,
        app: QApplication,
    ) -> None:
        """
        Windows'un sistem temasının Qt widget'larını istemeden
        koyulaştırmasını/aydınlatmasını önlemek için palette'i
        her zaman elle tanımlıyoruz.
        """

        tokens = self.tokens()

        palette = QPalette()

        palette.setColor(
            QPalette.ColorRole.Window,
            QColor(str(tokens["window_bg"])),
        )

        palette.setColor(
            QPalette.ColorRole.WindowText,
            QColor(str(tokens["text"])),
        )

        palette.setColor(
            QPalette.ColorRole.Base,
            QColor(str(tokens["surface"])),
        )

        palette.setColor(
            QPalette.ColorRole.AlternateBase,
            QColor(str(tokens["window_bg"])),
        )

        palette.setColor(
            QPalette.ColorRole.Text,
            QColor(str(tokens["text"])),
        )

        palette.setColor(
            QPalette.ColorRole.Button,
            QColor(str(tokens["surface"])),
        )

        palette.setColor(
            QPalette.ColorRole.ButtonText,
            QColor(str(tokens["text"])),
        )

        palette.setColor(
            QPalette.ColorRole.Highlight,
            QColor(str(tokens["accent_primary"])),
        )

        palette.setColor(
            QPalette.ColorRole.HighlightedText,
            QColor("#FFFFFF"),
        )

        app.setPalette(
            palette
        )


_theme_manager: ThemeManager | None = None


def get_theme_manager() -> ThemeManager:
    global _theme_manager

    if _theme_manager is None:
        _theme_manager = ThemeManager()

    return _theme_manager
