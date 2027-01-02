"""Pano. Yazılan her şey geri okunur: pano başka programda açıkken yazma
sessizce başarısız olabilir ve kesilen içerik kaybolurdu."""

from PySide6.QtCore import QMimeData
from PySide6.QtGui import QGuiApplication, QImage

IMAGE_MARK = "application/x-pdf-reme-image"
_PLAIN = "text/plain"
_STYLED = ("text/html", "text/rtf", "application/rtf")
_KEPT_CONTROLS = "\n\t"


def write_text(text: str) -> bool:
    clipboard = QGuiApplication.clipboard()
    clipboard.setText(text)

    return clipboard.text().replace("\r\n", "\n") == text


def write_image(image: QImage | None, mark: bytes) -> bool:
    """`mark`, panodakinin hangi kopya olduğunu gösterir. Öbür belge ve
    programlar yalnızca `image`'ı alır."""
    mime = QMimeData()
    mime.setData(IMAGE_MARK, mark)
    mime.setImageData(image)
    QGuiApplication.clipboard().setMimeData(mime)

    return _content().data(IMAGE_MARK) == mark


def read() -> QMimeData:
    """Panonun şimdiki hali; pano sonradan değişse de aynı kalır."""
    mime = _content()
    copy = QMimeData()

    for format_ in (IMAGE_MARK, *_STYLED):
        if mime.hasFormat(format_):
            copy.setData(format_, mime.data(format_))

    if _has_files(mime):
        copy.setUrls(mime.urls())
    elif mime.hasFormat(_PLAIN):
        copy.setText(mime.text())
    elif mime.hasImage():
        copy.setImageData(mime.imageData())

    return copy


def _has_files(mime: QMimeData) -> bool:
    """Web bağlantısı dosya değildir; yanında metni de bulunur."""
    return any(url.isLocalFile() for url in mime.urls())


def _content() -> QMimeData:
    # Boş veya okunamayan panoda Qt nesne vermez.
    return QGuiApplication.clipboard().mimeData() or QMimeData()


def plain_text(mime: QMimeData) -> str:
    """Yalnızca düz metin; biçimli içerik işlenmez, dosya yolu metin
    sayılmaz."""
    if not mime.hasFormat(_PLAIN) or _has_files(mime):
        return ""

    text = mime.text().replace("\r\n", "\n").replace("\r", "\n")

    return "".join(
        letter
        for letter in text
        if letter.isprintable() or letter in _KEPT_CONTROLS or letter.isspace()
    )


def is_styled(mime: QMimeData) -> bool:
    return any(mime.hasFormat(format_) for format_ in _STYLED)
