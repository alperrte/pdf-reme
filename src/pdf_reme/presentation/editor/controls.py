"""Editörün ortak denetimleri. Metinlerini anahtarla tutar; dil veya tema
değişince `refresh_controls` hepsini yeniler."""

from collections.abc import Callable

import qtawesome as qta
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import (
    QAccessible,
    QAccessibleAnnouncementEvent,
    QColor,
    QIcon,
    QPainter,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QToolButton,
    QWidget,
)

from pdf_reme.presentation.editor.palette import tones
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.stylesheet import scaled_text
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.widgets.icon_button import describe_button

_TOOL_HEIGHT = 34
_BUTTON_HEIGHT = 36
_ICON_SIZE = 17
_MENU_ICON_SIZE = 10
_DISABLED_OPACITY = 0.45
_NO_LIMIT = 16_777_215

Action = Callable[[], object]


def tr(key: str, **values: object) -> str:
    text = get_language_manager().tr(key)

    return text.format(**values) if values else text


def announce(
    source: QWidget, text: str, *, is_urgent: bool = False
) -> None:
    """Odağı taşımadan ekran okuyucuya söyler."""
    if not text:
        return

    event = QAccessibleAnnouncementEvent(source, text)

    if is_urgent:
        event.setPoliteness(QAccessible.AnnouncementPoliteness.Assertive)

    QAccessible.updateAccessibility(event)


def tool_height() -> int:
    return scaled_text(_TOOL_HEIGHT)


def tool_icon(name: str, color: str = "") -> QIcon:
    shades = tones()
    disabled = QColor(shades.muted)
    disabled.setAlphaF(_DISABLED_OPACITY)

    return qta.icon(
        name,
        color=color or shades.text,
        color_on=color or shades.active_text,
        color_disabled=disabled,
    )


class ToolButton(QToolButton):
    """Kenarlıksız araç düğmesi. Yazısı gizliyken de ipucu ve ekran okuyucu
    adı vardır."""

    def __init__(
        self,
        icon_name: str,
        text_key: str,
        on_click: Action | None = None,
        *,
        tip_key: str = "",
        shortcut: str = "",
        is_checkable: bool = False,
        is_labelled: bool = False,
        is_danger: bool = False,
    ) -> None:
        super().__init__()

        self._icon_name = icon_name
        self._text_key = text_key
        self._tip_key = tip_key or text_key
        self._shortcut = shortcut
        self._is_labelled = is_labelled
        self._is_danger = is_danger
        self._reason = ""

        self.setObjectName("editorTool")
        self.setProperty("danger", is_danger)
        self.setCheckable(is_checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(_ICON_SIZE, _ICON_SIZE))

        if on_click is not None:
            # `clicked` işaretli olup olmadığını da gönderir.
            self.clicked.connect(lambda: on_click())

        self.refresh()

    def set_labelled(self, is_labelled: bool) -> None:
        if is_labelled != self._is_labelled:
            self._is_labelled = is_labelled
            self.refresh()

    def show_reason(self, reason: str) -> None:
        """Düğme neden kullanılamıyor; boşsa kullanılabilir."""
        self.setEnabled(not reason)

        if reason != self._reason:
            self._reason = reason
            self.refresh()

    def refresh(self) -> None:
        text = tr(self._text_key)
        tip = tr(self._tip_key)
        height = tool_height()
        describe_button(
            self,
            self._reason
            or (f"{tip} ({self._shortcut})" if self._shortcut else tip),
        )
        self.setAccessibleName(text)
        self.setText(f"  {text}" if self._is_labelled else "")
        self.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            if self._is_labelled
            else Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        self.setFixedHeight(height)
        self.setMinimumWidth(0 if self._is_labelled else height)
        self.setMaximumWidth(_NO_LIMIT if self._is_labelled else height)
        self.setIcon(
            tool_icon(
                self._icon_name,
                get_theme_manager().accent_hex("red")
                if self._is_danger
                else "",
            )
        )


class PushButton(QPushButton):
    """Dolgulu (`is_primary`) veya çerçeveli düğme."""

    def __init__(
        self,
        text_key: str,
        on_click: Action,
        *,
        is_primary: bool = False,
    ) -> None:
        super().__init__()

        self._text_key = text_key
        self.setObjectName("editorPrimary" if is_primary else "editorPlain")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda: on_click())
        self.refresh()

    def refresh(self) -> None:
        self.setText(tr(self._text_key))
        self.setFixedHeight(scaled_text(_BUTTON_HEIGHT))


class Caption(QLabel):
    """Değişmeyen yazı."""

    def __init__(
        self, text_key: str, name: str = "editorLabel", *, wraps: bool = False
    ) -> None:
        super().__init__()

        self._text_key = text_key
        self.setObjectName(name)
        self.setWordWrap(wraps)
        self.refresh()

    def refresh(self) -> None:
        self.setText(tr(self._text_key))


class Choice(QComboBox):
    """Açılır oku temanın simgesiyle çizilen seçim kutusu."""

    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("editorField")
        self.refresh()

    def refresh(self) -> None:
        self.setFixedHeight(tool_height())

    def wheelEvent(self, event: object) -> None:
        # Paneli kaydırırken seçim değişmesin.
        event.ignore()

    def paintEvent(self, event: object) -> None:
        super().paintEvent(event)

        painter = QPainter(self)
        tool_icon("fa5s.chevron-down", tones().muted).paint(
            painter,
            self.width() - 2 * _MENU_ICON_SIZE - 2,
            (self.height() - _MENU_ICON_SIZE) // 2,
            _MENU_ICON_SIZE,
            _MENU_ICON_SIZE,
        )


def value_label(name: str = "editorText", *, wraps: bool = False) -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setWordWrap(wraps)

    return label


class MessageLabel(QLabel):
    """Boşken yer kaplamayan açıklama; belirdiğinde duyurulur."""

    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("editorNote")
        self.setWordWrap(True)
        self.hide()

    def show_message(self, text: str, *, is_urgent: bool = True) -> None:
        is_new = text != self.text()
        self.setText(text)
        self.setVisible(bool(text))

        if is_new:
            announce(self, text, is_urgent=is_urgent)


def separator(*, height: int = 0) -> QFrame:
    """`height` verilirse dikey, verilmezse yatay çizgi."""
    line = QFrame()
    line.setObjectName("editorLine")

    if height:
        line.setFixedSize(1, height)
    else:
        line.setFixedHeight(1)

    return line


def new_menu(parent: QWidget) -> QMenu:
    menu = QMenu(parent)
    menu.setObjectName("editorMenu")

    return menu


def attach_menu(button: QToolButton, fill: Callable[[QMenu], object]) -> None:
    """Menü her açılışta doldurulur: dili ve durumu hep günceldir."""
    menu = new_menu(button)

    def refill() -> None:
        menu.clear()
        fill(menu)

    menu.aboutToShow.connect(refill)
    button.setMenu(menu)
    button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)


def refresh_controls(root: QWidget) -> None:
    for kind in (ToolButton, PushButton, Caption, Choice):
        for control in root.findChildren(kind):
            control.refresh()


def repolish(widget: QWidget) -> None:
    """Stil sayfasının baktığı özellik değişince."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def panel_head(title: QLabel, close: ToolButton) -> QHBoxLayout:
    head = QHBoxLayout()
    head.setContentsMargins(16, 8, 10, 8)
    head.addWidget(title)
    head.addStretch()
    head.addWidget(close)

    return head


def scrolling(body: QWidget) -> QScrollArea:
    """Yazı büyütülünce panelin içeriği kesilmez, kayar."""
    area = QScrollArea()
    area.setObjectName("editorScroll")
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    area.setWidget(body)

    return area
