"""Çözülmüş içerik akışları ve baytlarının özgün yerleri."""

from bisect import bisect_right
from collections.abc import Sequence
from itertools import accumulate

from pdf_reme.domain.document.source import ContentSpan, StreamPosition

# Akışlar tek içerik gibi okunur ama iki sözcük birbirine yapışmaz: PDF
# akışların yalnızca sözcük sınırında bölünmesine izin verir (ISO 32000-1,
# 7.7.3.3).
_SEPARATOR = b"\n"


class ContentStreams:
    """Bir sayfanın veya formun akışları. `data` ayrıştırılan birleşik
    içeriktir; ondaki konumlar dışarıya ancak `span` ile çevrilerek verilir."""

    def __init__(self, streams: Sequence[bytes]) -> None:
        self._streams = tuple(streams)
        self._starts = tuple(
            accumulate(
                (len(stream) + len(_SEPARATOR) for stream in self._streams),
                initial=0,
            )
        )[:-1]
        self.data = _SEPARATOR.join(self._streams)

    def span(self, start: int, end: int) -> ContentSpan:
        """Birleşik içerikteki [start, end) aralığının özgün yeri. Bitiş, son
        baytın bulunduğu akışta yazılır; sonraki akışın başında değil."""
        if len(self._streams) == 1 and 0 <= start < end <= len(self.data):
            return ContentSpan(StreamPosition(0, start), StreamPosition(0, end))

        stream, offset = self._position(end - 1)

        return ContentSpan(
            StreamPosition(*self._position(start)),
            StreamPosition(stream, offset + 1),
        )

    def crosses_streams(self, start: int, end: int) -> bool:
        return len(self._streams) > 1 and (
            self._stream_at(start) != self._stream_at(end - 1)
        )

    def pieces(self, span: ContentSpan) -> tuple[bytes, ...]:
        """Aralığın özgün baytları; geçtiği her akış için bir parça."""
        first, last = span.start.stream, span.end.stream

        if last >= len(self._streams) or any(
            position.offset > len(self._streams[position.stream])
            for position in (span.start, span.end)
        ):
            raise ValueError("Aralık bu içerikte yok.")

        return tuple(
            self._streams[index][
                span.start.offset if index == first else 0 : (
                    span.end.offset if index == last else None
                )
            ]
            for index in range(first, last + 1)
        )

    def _stream_at(self, position: int) -> int:
        return bisect_right(self._starts, position) - 1

    def _position(self, position: int) -> tuple[int, int]:
        """Akışın sırası ve baytın oradaki yeri."""
        index = self._stream_at(position)
        offset = position - self._starts[index]

        # Araya konan ayırıcı belgede yoktur; hiçbir sözcük onunla başlamaz
        # veya bitmez.
        if offset >= len(self._streams[index]):
            raise ValueError("Konum hiçbir akışa ait değil.")

        return index, offset
