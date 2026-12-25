"""PDF'teki ve PDF'in yanındaki dijital imzaların yapısal tespiti.

İmzanın geçerliliği denetlenmez; yalnızca varlığı aranır.
"""

from pathlib import Path

import pikepdf
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    IndirectObject,
)

_SIGNATURE_TYPES = ("/Sig", "/DocTimeStamp")
_SIGNATURE_VALUE_KEYS = ("/Contents", "/Filter", "/SubFilter")
_DETACHED_SUFFIXES = (".p7s", ".sig", ".asc")


def contains_signature(pdf: pikepdf.Pdf) -> bool:
    """Boş imza alanı imza sayılmaz."""
    return any(_holds_signature(item) for item in pdf.objects)


def has_signed_field(reader: PdfReader) -> bool:
    """Tüm nesneleri okumadan yalnız form alanlarına ve belge izinlerine
    bakar; hasarlı form imzalı sayılmaz."""
    try:
        root = reader.root_object
        permissions = _resolve(root.get("/Perms"))

        if isinstance(permissions, DictionaryObject) and any(
            _is_signature(permission)
            for permission in map(_resolve, permissions.values())
            if isinstance(permission, DictionaryObject)
        ):
            return True

        form = _resolve(root.get("/AcroForm"))

        return isinstance(form, DictionaryObject) and _has_signed_child(
            form.get("/Fields")
        )
    except (
        PyPdfError,
        AttributeError,
        KeyError,
        TypeError,
        ValueError,
    ):
        return False


def find_detached_signature(source: Path) -> Path | None:
    """`belge.pdf` için `belge.pdf.p7s` veya `belge.p7s` gibi dosya."""
    for suffix in _DETACHED_SUFFIXES:
        for candidate in (
            source.with_name(source.name + suffix),
            source.with_suffix(suffix),
        ):
            if candidate.is_file():
                return candidate

    return None


def _has_signed_child(fields) -> bool:
    # Bozuk formda alanlar birbirini gösterebilir.
    visited = set()
    pending = [fields]

    while pending:
        item = pending.pop()

        if isinstance(item, IndirectObject):
            if item.idnum in visited:
                continue

            visited.add(item.idnum)
            item = item.get_object()

        if isinstance(item, ArrayObject):
            pending.extend(item)
        elif isinstance(item, DictionaryObject):
            value = _resolve(item.get("/V"))

            if isinstance(value, DictionaryObject) and _is_signature(value):
                return True

            pending.append(item.get("/Kids"))

    return False


def _resolve(value):
    return value.get_object() if value is not None else None


def _holds_signature(value) -> bool:
    """Nesnede veya içine gömülü (dolaylı olmayan)
    sözlüklerde imza sözlüğü arar."""
    # Özyineleme, derin iç içe nesnelerde sınırı aşar.
    pending = [value]

    while pending:
        value = pending.pop()

        if isinstance(value, pikepdf.Array):
            children = value
        elif isinstance(
            value,
            (pikepdf.Dictionary, pikepdf.Stream),
        ):
            if _is_signature(value) or _is_signed_field(value):
                return True

            children = value.values()
        else:
            continue

        pending.extend(
            child
            for child in children
            if isinstance(child, pikepdf.Object)
            and not child.is_indirect
        )

    return False


def _is_signature(value) -> bool:
    """Standart dışı araçlar `/ByteRange` veya `/Type` yazmayabilir."""
    return "/Contents" in value and (
        "/ByteRange" in value
        or "/SubFilter" in value
        or value.get("/Type") in _SIGNATURE_TYPES
    )


def _is_signed_field(value) -> bool:
    if value.get("/FT") != "/Sig":
        return False

    signature = value.get("/V")

    return isinstance(signature, pikepdf.Dictionary) and any(
        key in signature for key in _SIGNATURE_VALUE_KEYS
    )
