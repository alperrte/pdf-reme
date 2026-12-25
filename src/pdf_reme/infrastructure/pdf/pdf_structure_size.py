"""PDF yeniden kaydedilince akış dışı kısmın kaplayacağı yeri ölçer."""

import logging
import math
import zlib

import pikepdf

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import (
    PDF_OBJECT_ERRORS,
    ObjectId,
)

logger = logging.getLogger(__name__)

# Bir nesne akışına konan nesne sayısı (qpdf).
_OBJECTS_PER_STREAM = 100
# "12 0 obj", "stream", "endstream" ve "endobj" satırları ile çapraz
# başvuru kaydı.
_STREAM_FRAME_BYTES = 41
# Aynısı ve nesne akışının kendi sözlüğü.
_OBJECT_STREAM_FRAME_BYTES = 112
# Sıkıştırılan akışın sözlüğüne eklenen /Filter kaydı.
_FILTER_ENTRY_BYTES = 21
# Nesne akışı kullanılmayan dosyada satırlar ve 20 baytlık xref kaydı.
_OBJECT_FRAME_BYTES = 36
# Toplamı daha büyükse her parçanın yalnızca bir bölümü sıkıştırılır.
_COMPRESSED_BUDGET_BYTES = 32 * 1024 * 1024


def packed_structure_size(
    pdf: pikepdf.Pdf,
    referenced: set[ObjectId],
    uses_object_streams: bool,
    token: CancellationToken,
) -> int:
    """Akış sözlükleri açık, diğer nesneler nesne akışlarında yazılır."""
    plain = 0
    objects: list[bytes] = []

    for item in pdf.objects:
        token.raise_if_cancelled()

        # Sayılar Python değeri olarak gelir; çoğu stream uzunluğudur ve
        # kayıtta sözlüğe yazılır.
        if not isinstance(item, pikepdf.Object):
            continue

        try:
            if item.objgen not in referenced:
                continue

            if not isinstance(item, pikepdf.Stream):
                objects.append(item.unparse(resolved=True))
            elif item.get("/Type") not in (
                pikepdf.Name.ObjStm,
                pikepdf.Name.XRef,
            ):
                plain += len(item.stream_dict.unparse()) + _STREAM_FRAME_BYTES
        except PDF_OBJECT_ERRORS as error:
            logger.warning("Nesne ölçülemedi: %s", type(error).__name__)

    if not uses_object_streams:
        return plain + sum(
            len(data) + _OBJECT_FRAME_BYTES for data in objects
        )

    batches = [
        _object_stream(start + 1, objects[start : start + _OBJECTS_PER_STREAM])
        for start in range(0, len(objects), _OBJECTS_PER_STREAM)
    ]
    share = _measured_share(sum(map(len, batches)))

    return round(
        plain
        + len(batches) * _OBJECT_STREAM_FRAME_BYTES
        + sum(_deflated_size(batch, share, token) for batch in batches)
    )


def packed_streams_size(
    streams: list[pikepdf.Stream],
    token: CancellationToken,
) -> int:
    """Kayıtta Flate ile sıkıştırılacak akışların kaplayacağı yer."""
    share = _measured_share(sum(map(_length, streams)))
    packed = 0

    for stream in streams:
        try:
            data = stream.read_bytes()
            packed += _deflated_size(data, share, token)

            if "/Filter" not in stream:
                packed += _FILTER_ENTRY_BYTES
        except PDF_OBJECT_ERRORS:
            # İçinde JPEG gibi bir katman daha var: veri aynen yazılır.
            packed += _length(stream)

    return round(packed)


def _length(stream: pikepdf.Stream) -> int:
    return max(0, int(stream.get("/Length", 0)))


def _measured_share(total_bytes: int) -> float:
    return min(1.0, _COMPRESSED_BUDGET_BYTES / max(1, total_bytes))


def _object_stream(first_number: int, objects: list[bytes]) -> bytes:
    """Nesne numarası ve konum çiftleri, ardından nesneler."""
    offset = 0
    header = []

    for number, data in enumerate(objects, first_number):
        header.append(b"%d %d" % (number, offset))
        offset += len(data) + 1

    return b" ".join(header) + b"\n" + b"\n".join(objects)


def _deflated_size(
    data: bytes,
    share: float,
    token: CancellationToken,
) -> float:
    """Verinin baştan `share` kadarı sıkıştırılıp tümüne oranlanır."""
    token.raise_if_cancelled()
    part = data[: math.ceil(len(data) * share)]

    return len(zlib.compress(part)) * len(data) / max(1, len(part))
