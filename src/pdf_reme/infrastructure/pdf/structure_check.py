"""Üretilen PDF'in kaynakla aynı kalması gereken yanları. Farkı bulan
işlevler farkın adını, fark yoksa None döner."""

import logging
from decimal import Decimal

import pikepdf
from pikepdf import Name, Stream

from pdf_reme.application.compression.errors import CompressionErrorReason
from pdf_reme.infrastructure.pdf.pdf_source import source_rejected

logger = logging.getLogger(__name__)

# qpdf bu anahtarı kayıtta kendisi günceller.
_REWRITTEN_ROOT_KEYS = frozenset({"/Extensions"})


def document_difference(
    original: pikepdf.Pdf,
    output: pikepdf.Pdf,
) -> str | None:
    if output.is_encrypted:
        return "şifreleme"

    if len(original.pages) != len(output.pages):
        return "sayfa sayısı"

    if (
        set(original.Root.keys()) - _REWRITTEN_ROOT_KEYS
        != set(output.Root.keys()) - _REWRITTEN_ROOT_KEYS
    ):
        return "belge yapısı"

    for path in (("/Outlines", "/Count"), ("/AcroForm", "/Fields")):
        if _size_of(original.Root, *path) != _size_of(output.Root, *path):
            return path[0]

    return None


def page_frame_difference(
    page: pikepdf.Page,
    changed: pikepdf.Page,
    is_cropped: bool = False,
) -> str | None:
    """`is_cropped`: sayfanın görünen alanı bilerek değiştirildi."""
    if not (
        _numbers(page.mediabox) == _numbers(changed.mediabox)
        and page.rotation == changed.rotation
        and page.obj.get("/UserUnit") == changed.obj.get("/UserUnit")
        and (
            is_cropped
            or _numbers(page.cropbox) == _numbers(changed.cropbox)
        )
    ):
        return "sayfa boyutu"

    if len(page.obj.get("/Annots", [])) != len(
        changed.obj.get("/Annots", [])
    ):
        return "annotation"

    return None


def page_streams(page: pikepdf.Page) -> list[bytes]:
    contents = page.obj.get("/Contents")

    if contents is None:
        return []

    streams = [contents] if isinstance(contents, Stream) else contents

    return [
        stream.read_bytes()
        for stream in streams
        if isinstance(stream, Stream)
    ]


class InvalidImageSizeError(ValueError):
    """Boyutu okunamayan görselin aynı kaldığı söylenemez."""


def has_same_images(page: pikepdf.Page, changed: pikepdf.Page) -> bool:
    """Görselinin boyutu geçersiz olan kaynak, hasarlı sayılıp
    SourceRejectedError ile reddedilir."""
    try:
        images = _page_images(page)
    except InvalidImageSizeError as error:
        logger.warning("Kaynak görsel okunamadı: %s", error)
        raise source_rejected(CompressionErrorReason.SOURCE_CORRUPT) from error

    return images == _page_images(changed)


def _page_images(page: pikepdf.Page) -> dict[str, tuple]:
    """Görsellerin boyutu ve kodlaması; sıkıştırılmış verinin uzunluğu,
    kayıtta yalnızca eski filtrelerde değişebilir."""
    images = {}

    for name, item in page.resources.get("/XObject", {}).items():
        if isinstance(item, Stream) and item.get("/Subtype") == Name.Image:
            is_jpeg = item.get("/Filter") == Name.DCTDecode
            images[name] = (
                _image_length(item, "/Width"),
                _image_length(item, "/Height"),
                item.read_raw_bytes() if is_jpeg else None,
            )

    return images


def _image_length(image: Stream, key: str) -> int:
    value = image.get(key)

    if value is None:
        raise InvalidImageSizeError(f"{key} yok")

    # bool, int'in alt türüdür. Bazı üreticiler tam sayıyı 640.0 yazar.
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, Decimal))
        or value != int(value)
    ):
        raise InvalidImageSizeError(f"{key} tam sayı değil")

    if value < 1:
        raise InvalidImageSizeError(f"{key} pozitif değil")

    return int(value)


def _size_of(root, key: str, detail: str) -> int | None:
    parent = root.get(key)
    value = None if parent is None else parent.get(detail)

    if value is None or isinstance(value, int):
        return value

    return len(value)


def _numbers(box) -> list[float]:
    return [round(float(value), 3) for value in box]
