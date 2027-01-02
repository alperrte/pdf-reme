from pathlib import Path

import qtawesome as qta
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.presentation.app_info import APP_VERSION
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.release_notes import version_text
from pdf_reme.presentation.stylesheet import scaled_text
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.widgets.icon_button import describe_button

FLAGS_DIR = (
    Path(__file__).resolve().parents[2] / "resources" / "images" / "flags"
)

SIDEBAR_WIDTH = 296
_NAV_BUTTON_HEIGHT = 44
_MARGINS = 14, 8, 14, 16
_NAV_SPACING = 2
# Yalnızca simgelerin göründüğü dar menü.
_COMPACT_WIDTH = 68
_COMPACT_MARGINS = 8, 8, 8, 16
_COMPACT_NAV_SPACING = 1
# Alçak pencerede bütün simgeler kaydırmadan sığar.
_COMPACT_BUTTON_HEIGHT = 36
_COMPACT_LOW_BUTTON_HEIGHT = 31
_LOW_WINDOW_HEIGHT = 800
_NAV_ICON_SIZE = QSize(28, 20)
_FLAG_BUTTON_SIZE = QSize(44, 34)
_FLAG_ICON_SIZE = QSize(24, 18)
_THEME_BUTTON_SIZE = QSize(38, 38)
_THEME_ICON_SIZE = QSize(18, 18)

# Bölüm başlığı -> (sayfa, simge) sırası.
_SECTIONS = {
    "sidebar.section.general": (("dashboard", "fa5s.home"),),
    "sidebar.section.library": (
        ("library", "fa5s.folder"),
        ("favorites", "fa5s.star"),
        ("recent", "fa5s.history"),
        ("trash", "fa5s.trash-alt"),
    ),
    "sidebar.section.tools": (
        ("edit", "fa5s.edit"),
        ("convert", "fa5s.file-import"),
        ("pdf_to_images", "fa5s.images"),
        ("merge", "fa5s.object-group"),
        ("split", "fa5s.cut"),
        ("compress", "fa5s.compress-arrows-alt"),
        ("enhance", "fa5s.magic"),
        ("bates", "fa5s.sort-numeric-down"),
        ("security", "fa5s.lock"),
    ),
}

_LANGUAGES = (
    ("tr", "tr.png", "Türkçe"),
    ("en", "gb.png", "English"),
)


class Sidebar(QFrame):
    page_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.setObjectName("sidebar")

        self._language_manager = get_language_manager()
        self._theme_manager = get_theme_manager()

        self._buttons: dict[str, QPushButton] = {}
        self._nav_icons: dict[str, str] = {}
        self._section_labels: list[tuple[QLabel, str]] = []
        self._flag_buttons: dict[str, QPushButton] = {}

        # QButtonGroup kullanılmaz: grup Tab'ı yalnızca seçili öğede durdurur,
        # ok tuşları da odağı kaydırmadan görünmeyen öğeye taşır.
        self._active_button: QPushButton | None = None
        self._is_compact = False

        self._setup_ui()
        self.retranslate_ui()
        self.apply_theme()
        self.set_active_page("dashboard")

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*_MARGINS)
        layout.setSpacing(0)

        self._scroll_area = self._build_navigation()
        layout.addWidget(self._scroll_area, 1)

        # Ayarlar, dil ve tema menü kaysa da görünür kalır.
        divider = QFrame()
        divider.setObjectName("sidebarDivider")
        divider.setFixedHeight(1)

        layout.addSpacing(8)
        layout.addWidget(divider)
        layout.addSpacing(8)

        self._add_nav_button(layout, "settings", "fa5s.cog")

        layout.addSpacing(8)
        layout.addLayout(self._build_controls())
        layout.addSpacing(10)

        self._footer = QLabel()
        self._footer.setObjectName("sidebarFooter")
        self._footer.setWordWrap(True)
        layout.addWidget(self._footer)

    def _build_navigation(self) -> QScrollArea:
        scroll_area = QScrollArea()
        scroll_area.setObjectName("sidebarScrollArea")
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)

        navigation = QWidget()
        navigation.setObjectName("sidebarNavigation")

        layout = QVBoxLayout(navigation)
        layout.setContentsMargins(0, 0, 0, 2)
        layout.setSpacing(_NAV_SPACING)
        self._navigation_layout = layout

        for title_key, pages in _SECTIONS.items():
            label = QLabel()
            label.setObjectName("sidebarSectionTitle")
            self._section_labels.append((label, title_key))

            layout.addSpacing(8)
            layout.addWidget(label)

            for key, icon in pages:
                self._add_nav_button(layout, key, icon)

        layout.addStretch()
        scroll_area.setWidget(navigation)

        return scroll_area

    def _build_controls(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(2, 0, 2, 0)
        row.setSpacing(8)

        group = QButtonGroup(self)
        group.setExclusive(True)

        for language, flag_file, name in _LANGUAGES:
            button = QPushButton()
            button.setObjectName("sidebarFlagButton")
            button.setCheckable(True)
            button.setFixedSize(_FLAG_BUTTON_SIZE)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIcon(QIcon(str(FLAGS_DIR / flag_file)))
            button.setIconSize(_FLAG_ICON_SIZE)
            describe_button(button, name)
            button.clicked.connect(
                lambda _checked=False, lang=language:
                    self._language_manager.set_language(lang)
            )

            group.addButton(button)
            self._flag_buttons[language] = button
            row.addWidget(button)

        row.addStretch(1)

        self._theme_button = QPushButton()
        self._theme_button.setObjectName("sidebarThemeButton")
        self._theme_button.setFixedSize(_THEME_BUTTON_SIZE)
        self._theme_button.setIconSize(_THEME_ICON_SIZE)
        self._theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._theme_button.clicked.connect(self._theme_manager.toggle_theme)
        row.addWidget(self._theme_button)
        row.addStretch(0)
        self._controls = row

        return row

    def _add_nav_button(
        self, layout: QVBoxLayout, key: str, icon: str
    ) -> None:
        button = QPushButton()
        button.setProperty("navButton", True)
        button.setCheckable(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        button.setFixedHeight(_NAV_BUTTON_HEIGHT)
        button.setIconSize(_NAV_ICON_SIZE)
        button.clicked.connect(
            lambda _checked=False, page=key: self._handle_page_click(page)
        )

        self._buttons[key] = button
        self._nav_icons[key] = icon
        layout.addWidget(button)

    def _handle_page_click(self, page: str) -> None:
        self.set_active_page(page)
        self.page_requested.emit(page)

    def set_active_page(self, page: str) -> None:
        button = self._buttons.get(page)

        if button is None:
            return

        if self._active_button is not None:
            self._active_button.setChecked(False)

        self._active_button = button
        button.setChecked(True)
        self._reveal_active_button()

    @property
    def is_compact(self) -> bool:
        return self._is_compact

    def set_compact(self, is_compact: bool) -> None:
        """Dar menüde aynı öğeler yalnızca simgeleriyle durur."""
        if is_compact == self._is_compact:
            return

        self._is_compact = is_compact
        self.layout().setContentsMargins(
            *(_COMPACT_MARGINS if is_compact else _MARGINS)
        )
        self._navigation_layout.setSpacing(
            _COMPACT_NAV_SPACING if is_compact else _NAV_SPACING
        )

        for label, _ in self._section_labels:
            label.setVisible(not is_compact)

        for button in self._buttons.values():
            button.setProperty("compact", is_compact)
            button.style().polish(button)

        for button in self._flag_buttons.values():
            button.setVisible(not is_compact)

        # Dar menüde tek kalan tema düğmesi simgelerle aynı hizada durur.
        self._controls.setStretch(
            self._controls.count() - 1, 1 if is_compact else 0
        )
        self._footer.setVisible(not is_compact)
        self._fit_button_heights()
        self.retranslate_ui()
        self.apply_theme()

    def _fit_button_heights(self) -> None:
        if not self._is_compact:
            height = _NAV_BUTTON_HEIGHT
        elif self.height() < _LOW_WINDOW_HEIGHT:
            height = _COMPACT_LOW_BUTTON_HEIGHT
        else:
            height = _COMPACT_BUTTON_HEIGHT

        for button in self._buttons.values():
            button.setFixedHeight(height)

    def _reveal_active_button(self) -> None:
        if self._active_button is not None:
            self._scroll_area.ensureWidgetVisible(self._active_button)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._reveal_active_button()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_button_heights()
        self._reveal_active_button()

    def retranslate_ui(self) -> None:
        tr = self._language_manager.tr

        for label, title_key in self._section_labels:
            label.setText(tr(title_key))

        for key, button in self._buttons.items():
            name = tr(f"sidebar.nav.{key}")
            button.setText("" if self._is_compact else name)
            button.setToolTip(name if self._is_compact else "")
            button.setAccessibleName(name)

        self._scroll_area.setAccessibleName(tr("sidebar.accessible"))

        # Dil, Ayarlar ekranından da değişebilir.
        self._flag_buttons[
            self._language_manager.current_language
        ].setChecked(True)

        self._footer.setText(
            tr("sidebar.footer").format(
                version=version_text(APP_VERSION, tr)
            )
        )
        describe_button(self._theme_button, tr("topbar.theme_tooltip"))

    def apply_theme(self) -> None:
        self.setFixedWidth(
            _COMPACT_WIDTH if self._is_compact else scaled_text(SIDEBAR_WIDTH)
        )

        for key, button in self._buttons.items():
            button.setIcon(
                self._theme_manager.sidebar_icon(self._nav_icons[key])
            )

        self._theme_button.setIcon(
            qta.icon(
                "fa5s.moon" if self._theme_manager.is_dark else "fa5s.sun",
                color=str(self._theme_manager.tokens()["sidebar_theme_icon"]),
            )
        )

    @property
    def theme_button(self) -> QPushButton:
        return self._theme_button
