"""Editörde açılan ve dışarı aktarılan görsel dosyaları."""

from pathlib import Path

from PySide6.QtCore import QMimeData
from PySide6.QtWidgets import QFileDialog, QWidget

from pdf_reme.application.editing.images import ExportMode, ImageFormat
from pdf_reme.presentation.editor.controls import tr

IMAGE_SUFFIXES = (
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
)
_PNG = "PNG (*.png)"
_JPEG = "JPEG (*.jpg *.jpeg)"
# Verisi olduğu gibi yazılabilen biçimler; listede ilk sırada durur.
_ORIGINALS = {
    ImageFormat.JPEG: _JPEG,
    ImageFormat.JPEG_2000: "JPEG 2000 (*.jp2)",
}
_SUFFIXES = {
    _PNG: ".png",
    _JPEG: ".jpg",
    _ORIGINALS[ImageFormat.JPEG_2000]: ".jp2",
}


def pick_image(parent: QWidget) -> Path | None:
    patterns = " ".join(f"*{suffix}" for suffix in IMAGE_SUFFIXES)
    path, _ = QFileDialog.getOpenFileName(
        parent,
        tr("edit.image.pick"),
        "",
        f"{tr('edit.image.files')} ({patterns})",
    )

    return Path(path) if path else None


def pick_target(
    parent: QWidget, name: str, mode: ExportMode, format_: ImageFormat
) -> Path | None:
    filters = [_PNG, _JPEG]
    original = _ORIGINALS.get(format_)

    if mode is ExportMode.ORIGINAL and original is not None:
        filters = [original, *(one for one in filters if one != original)]

    path, chosen = QFileDialog.getSaveFileName(
        parent,
        tr(f"edit.image.export_{mode.name.lower()}"),
        f"{name}{_SUFFIXES[filters[0]]}",
        ";;".join(filters),
        # Var olan dosyanın üstüne yazılmaz; sormak yanıltıcı olurdu.
        options=QFileDialog.Option.DontConfirmOverwrite,
    )

    if not path:
        return None

    target = Path(path)

    if target.suffix.lower() in {*_SUFFIXES.values(), ".jpeg"}:
        return target

    return target.with_name(target.name + _SUFFIXES[chosen or filters[0]])


def local_image(mime: QMimeData) -> Path | None:
    """Bırakılan veya kopyalanan tek görsel dosyası."""
    paths = [
        Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()
    ]

    if len(paths) == 1 and paths[0].suffix.lower() in IMAGE_SUFFIXES:
        return paths[0]

    return None
