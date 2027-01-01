"""Editörde elle çizilen yüzeylerin renkleri. app.qss'teki editör bölümüyle
aynı tonlardır."""

from dataclasses import dataclass

from PySide6.QtGui import QColor

from pdf_reme.presentation.theme import get_theme_manager

# Sayfanın üstündeki işaretler temadan bağımsızdır: sayfa hep kâğıt rengidir.
PAPER = QColor("#FFFFFF")
MARK = QColor("#1D4FE0")
SELECTED = QColor(29, 79, 224, 62)
HOVERED = QColor(29, 79, 224, 14)
HOVERED_EDGE = QColor(29, 79, 224, 150)
FOUND = QColor(255, 196, 0, 92)
FOUND_ACTIVE = QColor(255, 122, 0, 120)
FOUND_EDGE = QColor("#9A3412")
WARNING = QColor("#B8461B")
WARNING_PAPER = QColor("#FFF4EC")
SHADOW = QColor(15, 25, 50)
INK = "#1B2436"


@dataclass(frozen=True)
class Tones:
    line: str
    hover: str
    active: str
    active_text: str
    text: str
    muted: str
    selection: str


_LIGHT = Tones(
    line="#D9E1ED",
    hover="#F0F4FB",
    active="#E3EBFF",
    active_text="#1D4FE0",
    text="#172033",
    muted="#526079",
    selection="#1D4FE0",
)
_DARK = Tones(
    line="#28324A",
    hover="#212A3E",
    active="#1E2F5C",
    active_text="#9CC0FF",
    text="#E6EAF2",
    muted="#A3ADC0",
    selection="#7FADFB",
)


def tones() -> Tones:
    return _DARK if get_theme_manager().is_dark else _LIGHT
