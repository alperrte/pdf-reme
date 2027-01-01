"""Ekleme, fazla `Q` içeren ve izin verilen en büyük sayfalarda da yapılır."""

from dataclasses import replace

import pytest
from pikepdf import Array

from pdf_reme.application.editing.images import ImagePlacement
from pdf_reme.domain.document.geometry import Matrix, Point
from tests.integration.editing_samples import (
    TURKISH_LETTERS,
    EmbeddedFont,
    add_page,
    open_session,
    write_document,
)
from tests.integration.image_samples import file_bytes, quarters
from tests.integration.test_mixed_editing import NOTE

A4 = (595, 842)
LARGEST = (14400, 14400)
LONG = (14400, 300)


def unusual_page(before, after, size):
    def build(pdf):
        font = EmbeddedFont(pdf, TURKISH_LETTERS)
        shown = b"BT /F1 14 Tf 60 100 Td " + font.show("Metin") + b" ET"
        page = add_page(pdf, before + shown + after, F1=font.object)
        page.MediaBox = Array([0, 0, *size])

    return build


def add_text(session):
    note = replace(NOTE, position=Point(200, 200))
    session.set_added_texts(0, (note,))


def add_image(session):
    image = session.load_image(file_bytes(quarters()))
    place = ImagePlacement(Matrix(100, 0, 0, 100, 200, 150))
    session.insert_image(0, image, place)


@pytest.mark.parametrize("add", [add_text, add_image])
@pytest.mark.parametrize(
    ("before", "after", "size"),
    [
        (b"", b" Q", A4),
        (b"", b" Q Q Q", A4),
        (b"Q ", b"", A4),
        (b"", b"", LARGEST),
        (b"Q ", b" Q", LARGEST),
        (b"", b" Q", LONG),
    ],
)
def test_addition_is_saved(tmp_path, add, before, after, size):
    source = write_document(
        tmp_path / "source.pdf",
        unusual_page(before, after, size),
    )
    original = source.read_bytes()
    output = tmp_path / "edited.pdf"

    with open_session(source) as session:
        add(session)
        session.save_as(output)

    assert source.read_bytes() == original

    with open_session(output) as session:
        page = session.page(0)

    text = "".join(glyph.text or "" for glyph in page.content.glyphs)
    assert "Metin" in text
    assert (add is add_image) == bool(page.images)
