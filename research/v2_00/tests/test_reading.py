import time
from contextlib import nullcontext

import pikepdf
import pytest
from editing_poc import content, fixtures
from editing_poc.content import ContentSource, Patch, apply_patches
from editing_poc.engines import qt_characters
from editing_poc.fonts import parse_to_unicode
from editing_poc.layout import TableCandidate, TextBlock, find_text, page_items
from editing_poc.matching import match_characters
from editing_poc.reader import Reason, read_page
from run_poc import EXPECTED_REFUSALS, GEOMETRIES, refusal_of_any_text

from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document


def test_byte_ranges_cover_the_source_instruction(tmp_path):
    source = fixtures.build(tmp_path / "a.pdf", fixtures.operators_document)

    with pikepdf.open(source) as pdf:
        content = read_page(pdf, 0)
        streams = [item.read_bytes() for item in pdf.pages[0].obj.Contents]
        scope = content.scopes[()]
        show = find_text(content.glyphs, "buyuk")[0][0].show
        stream, offset = scope.source.stream_position(show.instruction.start)

        assert streams[stream][offset:].startswith(b"(buyuk) Tj")
        # Her işlem kendi baytlarıyla yazılınca içerik aynı kalır.
        assert scope.source.patched(
            Patch(
                item.start, item.end, scope.source.data[item.start : item.end]
            )
            for item in scope.instructions
        ) == scope.source.data


def test_operands_outlive_the_document_they_were_read_in(monkeypatch):
    """Geçici belgeye bağlı kalan nesne, belge kapanınca süreci çökertir."""
    scratch = pikepdf.new()
    monkeypatch.setattr(content.pikepdf, "new", lambda: nullcontext(scratch))
    instructions = ContentSource(
        b"/P <</MCID 0>> BDC BT /F1 9 Tf [(a) 5 <62>] TJ (c) Tj ET EMC "
        b"BI /W 1 /H 1 /BPC 8 /CS /G ID \0\n EI",
        (),
    ).instructions()
    objects = [
        item
        for instruction in instructions
        for item in instruction.operands
        if isinstance(item, pikepdf.Object)
    ]

    # Satır içi görselin baytları nesne gibi yeniden okunmaz.
    assert instructions[-1].operands[-1].startswith(b"\0\n")
    assert len(objects) == 10
    assert not any(item.is_owned_by(scratch) for item in objects)


def test_overlapping_patches_are_rejected():
    with pytest.raises(ValueError):
        apply_patches(b"abcdef", [Patch(0, 3, b""), Patch(2, 4, b"")])


@pytest.mark.parametrize("name", GEOMETRIES)
def test_positions_match_qtpdf(tmp_path, name):
    source = fixtures.build(
        tmp_path / "a.pdf", fixtures.geometry_document(**GEOMETRIES[name])
    )

    with pikepdf.open(source) as pdf, open_document(source) as document:
        matches = match_characters(
            pdf.pages[0], read_page(pdf, 0).glyphs, qt_characters(document, 0)
        )

    assert len(matches) == 63
    assert all(match.is_same_text for match in matches)


def test_reading_order_and_table(tmp_path):
    source = fixtures.build(tmp_path / "a.pdf", fixtures.layout_document)

    with pikepdf.open(source) as pdf:
        contents = [read_page(pdf, page) for page in range(3)]

    _, columns, table = (
        page_items(content.lines, content.glyphs) for content in contents
    )

    assert [item.text for item in columns if isinstance(item, TextBlock)][1:] == [
        "\n".join(lines) for lines in fixtures.COLUMNS
    ]
    assert [
        item.cells for item in table if isinstance(item, TableCandidate)
    ] == [fixtures.TABLE]


@pytest.mark.parametrize("name", fixtures.UNSUPPORTED)
def test_unsupported_content_is_refused(tmp_path, name):
    source = fixtures.build_unsupported(name, tmp_path / "source.pdf")
    original = source.read_bytes()
    output = tmp_path / "output.pdf"

    assert refusal_of_any_text(source, output) == EXPECTED_REFUSALS[name]
    assert not output.exists()
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    "body",
    [
        b"<0000> <FFFF> <0041>\n" * 50_000,
        b"<0000> <FFFF> <" + b"0041" * 100_000 + b">\n",
        b"begin" * 100_000,
    ],
    ids=["repeated", "long_text", "nested"],
)
def test_hostile_character_map_is_bounded(body):
    data = b"beginbfrange\n" + body + b"endbfrange"
    start = time.perf_counter()

    assert parse_to_unicode(data) == {}
    assert time.perf_counter() - start < 2


def test_character_map_ranges():
    data = (
        b"beginbfchar <01> <00660069> endbfchar "
        b"beginbfrange <10> <12> <0041> <20> <21> [<0061> <0062>] endbfrange"
    )

    assert parse_to_unicode(data) == {
        0x01: "fi",
        0x10: "A",
        0x11: "B",
        0x12: "C",
        0x20: "a",
        0x21: "b",
    }


def test_image_bytes_are_not_read_as_text(tmp_path):
    ghost = b" EI Q q BT /F1 24 Tf 100 600 Td (Hayalet) Tj ET "
    header = b"q 200 0 0 20 100 500 cm BI /W %d /H 1 /CS /G /BPC 8 ID "
    content = header % len(ghost) + ghost + b"\nEI Q"
    path = fixtures.build(
        tmp_path / "source.pdf",
        lambda pdf: fixtures.add_page(
            pdf, content, Font=pikepdf.Dictionary(F1=fixtures.core_font())
        ),
    )

    with pikepdf.open(path) as pdf:
        assert read_page(pdf, 0).problems == {Reason.DAMAGED_CONTENT}
