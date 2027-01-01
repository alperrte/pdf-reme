"""Çizim kütüphanesine verilmeden önce JPEG 2000 görsellerin denetimi.

PDFium, renk alanı görselin kendisinden çok bileşen isteyen JPEG 2000
görselde hata vermez, uygulamayı kapatır. Python bunu yakalayamaz; böyle bir
belge bu yüzden hiç yüklenmez."""

import re
from collections.abc import Iterator
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import pikepdf
from pikepdf import Array, Dictionary, Name, Stream

from pdf_reme.infrastructure.pdf.jpx_header import component_count
from pdf_reme.infrastructure.pdf.pdf_decode_limits import (
    MAX_STREAM_BYTES,
    last_filter_input,
)

_READ_ERRORS = (
    pikepdf.PasswordError,
    pikepdf.PdfError,
    pikepdf.QpdfRuntimeError,
    pikepdf.DataDecodingError,
    ArithmeticError,
    AttributeError,
    IndexError,
    KeyError,
    TypeError,
    ValueError,
)
_JPX_MARK = "JPX"
# PDF adlarında harf `#` ve onaltılık koduyla da yazılabilir.
_JPX_NAME = re.compile(rb"(?:J|#4[Aa])(?:P|#50)(?:X|#58)")
_CHECKED_FILES = 64

# PDFium bu adları görselin kendi bileşen sayısıyla karşılaştırır; sayfa
# onları `/Default…` ile başka bir alana yönlendirmişse karşılaştırmaz.
_DEVICE_DEFAULTS = {
    "/DeviceGray": "/DefaultGray",
    "/G": "/DefaultGray",
    "/DeviceRGB": "/DefaultRGB",
    "/RGB": "/DefaultRGB",
    "/DeviceCMYK": "/DefaultCMYK",
    "/CMYK": "/DefaultCMYK",
}
_COMPONENTS = {
    "/CalGray": 1,
    "/Indexed": 1,
    "/I": 1,
    "/Separation": 1,
    "/CalRGB": 3,
    "/Lab": 3,
    "/CalCMYK": 4,
}


def is_drawable(path: Path) -> bool:
    """Belge çizim kütüphanesine güvenle verilebilir mi?"""
    try:
        status = path.stat()

        return _is_file_drawable(path, status.st_size, status.st_mtime_ns)
    except OSError:
        # Okunamayan dosyayı çizim kütüphanesi de açamaz.
        return False


def is_data_drawable(data: bytes) -> bool:
    try:
        with pikepdf.open(BytesIO(data)) as pdf:
            return _has_drawable_images(pdf)
    except _READ_ERRORS:
        return not _JPX_NAME.search(data)


@lru_cache(maxsize=_CHECKED_FILES)
def _is_file_drawable(path: Path, _size: int, _modified: int) -> bool:
    try:
        with pikepdf.open(path) as pdf:
            return _has_drawable_images(pdf)
    except _READ_ERRORS:
        # Denetlenemeyen belge ancak içinde böyle bir görsel yoksa çizilir.
        return not _JPX_NAME.search(path.read_bytes())


def _has_drawable_images(pdf: pikepdf.Pdf) -> bool:
    images = [
        item
        for item in pdf.objects
        if isinstance(item, Stream)
        and "/ColorSpace" in item
        and _JPX_MARK in str(item.get("/Filter", ""))
    ]

    if not images:
        return True

    named = _named_spaces(pdf)

    return all(_is_image_drawable(image, named) for image in images)


def _named_spaces(pdf: pikepdf.Pdf) -> dict[str, list[pikepdf.Object]]:
    """Belgedeki kaynak sözlüklerinin renk alanları. Aynı ad sayfadan sayfaya
    başka alanı gösterebilir; hepsi alınır."""
    named: dict[str, list[pikepdf.Object]] = {}

    for spaces in _space_dictionaries(pdf):
        for name, space in spaces.items():
            named.setdefault(name, []).append(space)

    return named


def _space_dictionaries(pdf: pikepdf.Pdf) -> Iterator[Dictionary]:
    for item in pdf.objects:
        # Kaynak sözlüğü ayrı nesne de sayfanın veya formun parçası da olur.
        entries = item.stream_dict if isinstance(item, Stream) else item

        if not isinstance(entries, Dictionary):
            continue

        for holder in (entries, entries.get("/Resources")):
            if isinstance(holder, Dictionary):
                spaces = holder.get("/ColorSpace")

                if isinstance(spaces, Dictionary):
                    yield spaces


def _is_image_drawable(
    image: Stream, named: dict[str, list[pikepdf.Object]]
) -> bool:
    expected = _expected_components(image.ColorSpace, named)

    # Tek bileşeni her görsel karşılar.
    return expected <= 1 or expected <= component_count(
        last_filter_input(image, MAX_STREAM_BYTES)
    )


def _expected_components(
    space: pikepdf.Object, named: dict[str, list[pikepdf.Object]]
) -> int:
    """Renk alanının isteyebileceği en çok bileşen; cihaz renginde 0.
    Tanınmayan alanda ValueError verir."""
    if isinstance(space, Array) and len(space) == 1:
        space = space[0]

    if isinstance(space, Name):
        name = str(space)
        name = _DEVICE_DEFAULTS.get(name, name)
        targets = named.get(name, [])

        return max(
            (
                _expected_components(target, {})
                for target in targets
                if not isinstance(target, Name)
            ),
            default=0,
        )

    family = str(space[0])

    if family == "/ICCBased":
        return int(space[1].N)

    if family in ("/DeviceN", "/NChannel"):
        return len(space[1])

    if family not in _COMPONENTS:
        raise ValueError(f"Tanınmayan renk alanı: {family}")

    return _COMPONENTS[family]
