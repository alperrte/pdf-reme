from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import (
    QObject,
    QRectF,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    Signal,
)
from PySide6.QtGui import QImage, QImageReader, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QLabel
from shiboken6 import isValid

_CACHE_LIMIT = 200

# (yol, değişim zamanı, boyut, köşe yarıçapı, ekran ölçeği)
_Key = tuple[str, int, int, int, float]


def show_image_thumbnail(
    label: QLabel,
    path: str | Path,
    size: int,
    radius: int,
) -> bool:
    """Görselin yuvarlatılmış küçük resmini etikete koyar.

    Önbellekte yoksa dosya arka planda okunur ve False döner; resim hazır
    olunca etikete yerleşir. Okunamayan dosyada etiket olduğu gibi kalır.
    """
    file_path = Path(path)

    try:
        modified = file_path.stat().st_mtime_ns
    except OSError:
        return False

    return _get_loader().show(
        label,
        (str(file_path), modified, size, radius, label.devicePixelRatioF()),
    )


class _ThumbnailLoader(QObject):
    """Okunan görselleri arayüz iş parçacığında etiketlere dağıtır."""

    # anahtar, görüntü
    _loaded = Signal(object, QImage)

    def __init__(self) -> None:
        super().__init__()

        self._cache: OrderedDict[_Key, QPixmap] = OrderedDict()
        self._waiting: dict[_Key, list[QLabel]] = {}

        self._loaded.connect(self._on_loaded)

    def show(self, label: QLabel, key: _Key) -> bool:
        cached = self._cache.get(key)

        if cached is not None:
            self._cache.move_to_end(key)
            label.setPixmap(cached)
            return True

        waiting = self._waiting.setdefault(key, [])
        waiting.append(label)

        if len(waiting) == 1:
            QThreadPool.globalInstance().start(
                _ThumbnailTask(key, self._loaded.emit)
            )

        return False

    def _on_loaded(self, key: _Key, image: QImage) -> None:
        labels = self._waiting.pop(key, [])

        if image.isNull():
            return

        _path, _modified, _size, radius, ratio = key
        pixmap = _rounded(image, radius, ratio)
        self._cache[key] = pixmap

        for label in labels:
            # Etiket, okuma sürerken silinmiş olabilir.
            if isValid(label):
                label.setPixmap(pixmap)

        while len(self._cache) > _CACHE_LIMIT:
            self._cache.popitem(last=False)


class _ThumbnailTask(QRunnable):
    def __init__(self, key: _Key, report) -> None:
        super().__init__()

        self._key = key
        self._report = report

    def run(self) -> None:
        path, _modified, size, _radius, ratio = self._key
        self._report(self._key, _read_scaled(path, round(size * ratio)))


_loader: _ThumbnailLoader | None = None


def _get_loader() -> _ThumbnailLoader:
    global _loader

    if _loader is None:
        _loader = _ThumbnailLoader()

    return _loader


def _read_scaled(path: str, pixel_size: int) -> QImage:
    reader = QImageReader(path)
    reader.setAutoTransform(True)

    source_size = reader.size()

    if source_size.isValid() and not source_size.isEmpty():
        scale = pixel_size / min(source_size.width(), source_size.height())

        # Tam çözünürlüklü görseli belleğe almadan, okurken küçült.
        if scale < 1:
            reader.setScaledSize(
                QSize(
                    max(pixel_size, round(source_size.width() * scale)),
                    max(pixel_size, round(source_size.height() * scale)),
                )
            )

    image = reader.read()

    if image.isNull():
        return image

    return image.scaled(
        pixel_size,
        pixel_size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )


def _rounded(image: QImage, radius: int, ratio: float) -> QPixmap:
    """Görseli kareye "cover" biçiminde kırpıp köşelerini yuvarlatır."""
    pixel_size = min(image.width(), image.height())

    result = QPixmap(pixel_size, pixel_size)
    result.fill(Qt.GlobalColor.transparent)

    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    clip = QPainterPath()
    clip.addRoundedRect(
        QRectF(0, 0, pixel_size, pixel_size), radius * ratio, radius * ratio
    )
    painter.setClipPath(clip)
    painter.drawImage(
        (pixel_size - image.width()) // 2,
        (pixel_size - image.height()) // 2,
        image,
    )
    painter.end()

    result.setDevicePixelRatio(ratio)

    return result
