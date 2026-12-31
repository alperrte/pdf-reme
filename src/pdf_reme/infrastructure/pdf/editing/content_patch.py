"""İçerik akışında yalnızca belirli komutların baytlarını değiştirme."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from pdf_reme.domain.document.source import ContentSpan

# Akışlar yalnızca sözcük sınırında bölünür; birleştirilirken de iki sözcük
# yapışmamalıdır (ISO 32000-1, 7.7.3.3).
_SEPARATOR = b"\n"


@dataclass(frozen=True, slots=True)
class Patch:
    span: ContentSpan
    # Komşu komutlarla yapışmasın diye boşlukla sarılmış yeni baytlar.
    data: bytes


def patched_streams(
    streams: Sequence[bytes], patches: Iterable[Patch]
) -> list[bytes | None]:
    """Değişmeyen akış için None verilir. Bir komut iki akışa bölünmüşse
    bütün akışlar tek akışta birleşir."""
    ordered = sorted(patches, key=lambda patch: patch.span.start, reverse=True)

    if any(
        patch.span.start.stream != patch.span.end.stream for patch in ordered
    ):
        return [_merged(streams, ordered)]

    result: list[bytes | None] = [None] * len(streams)

    for patch in ordered:
        start, end = patch.span.start, patch.span.end
        data = result[start.stream]

        if data is None:
            data = streams[start.stream]

        result[start.stream] = (
            data[: start.offset] + patch.data + data[end.offset :]
        )

    return result


def _merged(streams: Sequence[bytes], ordered: Iterable[Patch]) -> bytes:
    data = _SEPARATOR.join(streams)
    starts = [0]

    for stream in streams:
        starts.append(starts[-1] + len(stream) + len(_SEPARATOR))

    for patch in ordered:
        start, end = patch.span.start, patch.span.end
        data = (
            data[: starts[start.stream] + start.offset]
            + patch.data
            + data[starts[end.stream] + end.offset :]
        )

    return data
