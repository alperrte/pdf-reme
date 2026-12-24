"""Birebir aynı olan akışları (font, renk profili, görsel) teke indirir."""

import hashlib
import logging
from collections import defaultdict

import pikepdf
from pikepdf import Array, Dictionary, Name, Stream

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)

logger = logging.getLogger(__name__)

# Aynı fontun kopyaları kendi XMP kopyalarına başvurabilir: iç halka
# birleşince dıştakiler de eşitlenir. Sınır, düşman bir zinciri keser.
_MAX_ROUNDS = 5
_CONTAINERS = (Array, Dictionary, Stream)
_SKIPPED_TYPES = (Name.ObjStm, Name.XRef)
_OBJECT_ERRORS = (
    pikepdf.PdfError,
    AttributeError,
    TypeError,
    ValueError,
)

ObjectId = tuple[int, int]
_Digests = dict[ObjectId, bytes]


def deduplicate_streams(
    pdf: pikepdf.Pdf,
    token: CancellationToken,
) -> None:
    """Kopyalara giden başvurular ilk örneğe çevrilir. Başvurusuz kalan
    kopyalar kayıtta kendiliğinden düşer."""
    streams = _shareable_streams(pdf)
    digests: _Digests = {}

    for _ in range(_MAX_ROUNDS):
        duplicates = find_duplicates(streams, token, digests)

        if not duplicates:
            return

        _redirect(pdf, duplicates, token)
        streams = [
            stream for stream in streams if stream.objgen not in duplicates
        ]


def find_duplicates(
    streams: list,
    token: CancellationToken,
    digests: _Digests | None = None,
) -> dict[ObjectId, Stream]:
    """Kopyanın kimliğine karşılık korunacak ilk örnek."""
    digests = {} if digests is None else digests
    by_length: dict[int, list] = defaultdict(list)

    for stream in streams:
        length = stream.get("/Length")

        if isinstance(length, int) and length > 0:
            by_length[length].append(stream)

    # (veri özeti, sözlük metni) → ilk örnek.
    originals: dict[tuple[bytes, bytes], Stream] = {}
    duplicates: dict[ObjectId, Stream] = {}

    for group in by_length.values():
        if len(group) < 2:
            continue

        for stream in group:
            token.raise_if_cancelled()

            try:
                key = (_digest(stream, digests), _signature(stream))
            except _OBJECT_ERRORS as error:
                logger.warning("Akış okunamadı: %s", type(error).__name__)
                continue

            original = originals.setdefault(key, stream)

            if original is not stream:
                duplicates[stream.objgen] = original

    return duplicates


def _shareable_streams(pdf: pikepdf.Pdf) -> list:
    contents = set()

    for page in pdf.pages:
        value = page.obj.get("/Contents")
        items = value if isinstance(value, Array) else [value]
        contents.update(
            item.objgen for item in items if isinstance(item, Stream)
        )

    return [
        item
        for item in pdf.objects
        if is_shareable(item) and item.objgen not in contents
    ]


def is_shareable(item) -> bool:
    """Sayfa ve form içeriği sayfaya özgü kabul edilir, birleştirilmez."""
    try:
        return (
            isinstance(item, Stream)
            and item.get("/Subtype") != Name.Form
            and item.get("/Type") not in _SKIPPED_TYPES
        )
    except _OBJECT_ERRORS:
        return False


def _digest(stream, digests: _Digests) -> bytes:
    if stream.objgen not in digests:
        digests[stream.objgen] = hashlib.sha256(
            stream.read_raw_bytes()
        ).digest()

    return digests[stream.objgen]


def _signature(stream) -> bytes:
    """Sözlüğün metni; dolaylı değerler başvuru olarak yazılır. Uzunluk
    zaten eşittir ve ayrı bir nesnede durabilir."""
    return b"\n".join(
        key.encode("utf-8", "surrogateescape") + b" " + _unparse(value)
        for key, value in sorted(stream.items())
        if key != "/Length"
    )


def _unparse(value) -> bytes:
    if isinstance(value, pikepdf.Object):
        return value.unparse()

    return repr(value).encode()


def _redirect(
    pdf: pikepdf.Pdf,
    duplicates: dict[ObjectId, Stream],
    token: CancellationToken,
) -> None:
    pending = [item for item in pdf.objects if isinstance(item, _CONTAINERS)]
    pending.append(pdf.trailer)

    while pending:
        token.raise_if_cancelled()
        container = pending.pop()

        try:
            entries = list(
                enumerate(container)
                if isinstance(container, Array)
                else container.items()
            )
        except _OBJECT_ERRORS as error:
            # Buradaki başvurular kopyayı göstermeyi sürdürür.
            logger.warning("Nesne okunamadı: %s", type(error).__name__)
            continue

        for key, value in entries:
            if not isinstance(value, _CONTAINERS):
                continue

            if not value.is_indirect:
                pending.append(value)
            elif value.objgen in duplicates:
                container[key] = duplicates[value.objgen]
