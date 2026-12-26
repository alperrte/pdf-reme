"""Uygulama stil sayfası ve kullanıcının seçtiği yazı boyutu."""

import re
from pathlib import Path

from PySide6.QtWidgets import QApplication

from pdf_reme.presentation import app_settings

_STYLESHEET_PATH = (
    Path(__file__).resolve().parents[1] / "resources" / "styles" / "app.qss"
)
_FONT_SIZE = re.compile(r"(font-size:\s*)(\d+)px")

_TEXT_SCALES = {"normal": 1.0, "large": 1.15, "xlarge": 1.3}


def scaled_text(pixels: int) -> int:
    """Stil sayfası dışında çizilen yazının ve yazıya bağlı ölçünün karşılığı."""
    return round(pixels * _TEXT_SCALES[app_settings.text_size()])


def load_stylesheet(app: QApplication) -> None:
    """Stil sayfasını seçili yazı boyutuyla uygular."""
    app.setStyleSheet(
        _FONT_SIZE.sub(
            lambda match: f"{match[1]}{scaled_text(int(match[2]))}px",
            _STYLESHEET_PATH.read_text(encoding="utf-8"),
        )
    )
