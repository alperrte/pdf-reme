from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QPushButton

from pdf_reme.presentation.theme import get_theme_manager

_ICON_BUTTON_SIZE = 30


def describe_button(
    button: QAbstractButton, text: str, *, subject: str = ""
) -> None:
    """Yazısız düğmenin ipucunu ve ekran okuyucu adını verir.

    `subject` (ör. dosya adı) aynı düğmenin yinelendiği listelerde satırı
    ayırt ettirir; ipucunda gösterilmez.
    """
    button.setToolTip(text)
    button.setAccessibleName(f"{text}: {subject}" if subject else text)


def icon_button(
    icon_name: str,
    callback: Callable[[], object],
    *,
    text: str = "",
    subject: str = "",
    enabled: bool = True,
) -> QPushButton:
    """Dosya satırlarındaki küçük, yalnız simgeli düğme."""
    button = QPushButton()
    button.setObjectName("opIconButton")
    button.setFixedSize(_ICON_BUTTON_SIZE, _ICON_BUTTON_SIZE)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setIcon(get_theme_manager().control_icon(icon_name))
    button.setEnabled(enabled)
    button.clicked.connect(callback)
    describe_button(button, text, subject=subject)

    return button
