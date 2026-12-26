"""Belge türlerinin PDF-REME simgeleri (kaynak: brand/file-types)."""

from functools import cache
from pathlib import Path

from PySide6.QtGui import QIcon

_ICONS_DIR = (
    Path(__file__).resolve().parents[1] / "resources" / "images" / "file-types"
)

DOCUMENT_TYPES = ("pdf", "word", "powerpoint", "excel", "image")
_UNKNOWN_TYPE = "file"

FILE_ICON_SIZE = 30


@cache
def document_icon(document_type: str | None) -> QIcon:
    """Kart, satır, süzgeç ve pencerelerin kullandığı ortak simge."""
    name = document_type if document_type in DOCUMENT_TYPES else _UNKNOWN_TYPE

    return QIcon(str(_ICONS_DIR / f"{name}.png"))
