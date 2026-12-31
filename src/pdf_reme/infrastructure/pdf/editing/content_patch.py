"""İçerik akışında yalnızca belirli komutların baytlarını değiştirme."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from pdf_reme.domain.document.source import ContentSpan


@dataclass(frozen=True, slots=True)
class Patch:
    span: ContentSpan
    # Komşu komutlarla yapışmasın diye boşlukla sarılmış yeni baytlar.
    data: bytes


def patched_streams(
    streams: Sequence[bytes], patches: Iterable[Patch]
) -> list[bytes | None]:
    """Değişmeyen akış için None verilir. Akış sayısı değişmez: birkaç akışa
    bölünmüş komutun yerine yazılan ilk akışa konur, komutun sonraki akışlardaki
    parçaları silinir."""
    result: list[bytes | None] = [None] * len(streams)

    def current(index: int) -> bytes:
        data = result[index]

        return streams[index] if data is None else data

    for patch in sorted(patches, key=lambda item: item.span.start, reverse=True):
        start, end = patch.span.start, patch.span.end
        head = current(start.stream)[: start.offset] + patch.data
        tail = current(end.stream)[end.offset :]

        if start.stream == end.stream:
            result[start.stream] = head + tail
            continue

        result[start.stream] = head
        result[start.stream + 1 : end.stream] = [b""] * (
            end.stream - start.stream - 1
        )
        result[end.stream] = tail

    return result
