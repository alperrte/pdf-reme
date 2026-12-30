"""Birleşik içerikteki yerlerin özgün akışlara dönüşü."""

import pytest

from pdf_reme.domain.document.source import ContentSpan, StreamPosition
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams


def span(first, start, last, end):
    return ContentSpan(StreamPosition(first, start), StreamPosition(last, end))


# "AB CD" ve "EF G" birleşince ikincisi 6. baytta başlar; 5. bayt araya konan
# ayırıcıdır.
STREAMS = ContentStreams([b"AB CD", b"EF G"])


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (0, 2, span(0, 0, 0, 2)),
        (3, 5, span(0, 3, 0, 5)),
        (6, 8, span(1, 0, 1, 2)),
        (9, 10, span(1, 3, 1, 4)),
        (3, 8, span(0, 3, 1, 2)),
    ],
    ids=["first", "ends the stream", "starts the next", "last", "crosses"],
)
def test_position_is_that_of_the_original_stream(start, end, expected):
    assert STREAMS.span(start, end) == expected


def test_empty_streams_keep_their_index():
    streams = ContentStreams([b"", b"q", b"", b"", b"Q"])

    assert streams.data == b"\nq\n\n\nQ"
    assert streams.span(1, 2) == span(1, 0, 1, 1)
    assert streams.span(5, 6) == span(4, 0, 4, 1)
    assert streams.span(1, 6) == span(1, 0, 4, 1)


@pytest.mark.parametrize(
    ("streams", "expected"),
    [
        ([b"AB CD", b"EF G"], (b"CD", b"EF")),
        ([b"AB CD", b"", b"EF G"], (b"CD", b"", b"EF")),
    ],
)
def test_original_bytes_come_back_without_the_separator(streams, expected):
    content = ContentStreams(streams)
    start = content.data.index(b"CD")
    end = content.data.index(b"EF") + 2

    assert content.crosses_streams(start, end)
    assert content.pieces(content.span(start, end)) == expected


@pytest.mark.parametrize(
    ("start", "end"), [(5, 7), (3, 6)], ids=["start", "end"]
)
def test_separator_is_never_reported_as_document_content(start, end):
    with pytest.raises(ValueError, match="akış"):
        STREAMS.span(start, end)


@pytest.mark.parametrize(
    "wrong",
    [span(2, 0, 2, 1), span(0, 0, 0, 6), span(0, 9, 1, 2), span(0, 1, 2, 1)],
)
def test_span_of_other_content_is_refused(wrong):
    with pytest.raises(ValueError, match="yok"):
        STREAMS.pieces(wrong)


def test_every_token_of_many_streams_maps_back_to_itself():
    """Ayırıcılar biriktikçe kayma büyürdü; her akış ayrı denetlenir."""
    streams = [b"%d q" % number for number in range(50)]
    content = ContentStreams(streams)
    position = 0

    for index, stream in enumerate(streams):
        found = content.span(position, position + len(stream))

        assert found == span(index, 0, index, len(stream))
        assert content.pieces(found) == (stream,)

        position += len(stream) + 1
