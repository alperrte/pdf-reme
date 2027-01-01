"""Düzenlemeden sonra çizilmeyen görselin verisi çıktıda kalmaz."""

import pikepdf
import pytest
from pikepdf import Dictionary, Name

from pdf_reme.application.editing.images import ImageChange
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.editing.unused_objects import unused_objects
from tests.integration.editing_samples import open_session, write_document
from tests.integration.image_samples import (
    BLUE,
    file_bytes,
    images,
    picture_page,
    placement,
    quarters,
    select,
)

PHOTO = (200, 0, 0, 200, 100, 400)


def image_count(path):
    with pikepdf.open(path) as pdf:
        return sum(
            isinstance(item, pikepdf.Stream)
            and item.get("/Subtype") == Name.Image
            for item in pdf.objects
        )


def saved_count(session, path):
    session.save_as(path)

    return image_count(path)


def test_the_data_of_a_deleted_image_leaves_the_output(tmp_path):
    source = write_document(
        tmp_path / "source.pdf", picture_page(("Im0", quarters(), PHOTO))
    )

    with open_session(source) as session:
        session.change_image(select(session), None)
        assert saved_count(session, tmp_path / "deleted.pdf") == 0

        session.undo()
        assert len(images(session)) == 1
        assert saved_count(session, tmp_path / "restored.pdf") == 1


def test_only_the_last_replacement_is_written(tmp_path):
    source = write_document(
        tmp_path / "source.pdf", picture_page(("Im0", quarters(), PHOTO))
    )

    with open_session(source) as session:
        place = placement(session)

        for shade in range(3):
            picture = session.load_image(file_bytes(quarters((shade, 9, 9))))
            session.change_image(select(session), ImageChange(place, picture))

        assert saved_count(session, tmp_path / "result.pdf") == 1


def test_another_use_on_the_page_keeps_the_data(tmp_path):
    source = write_document(
        tmp_path / "source.pdf",
        picture_page(
            ("Im0", quarters(), PHOTO),
            (
                "Im1",
                quarters(BLUE),
                (
                    b"q 90 0 0 90 400 100 cm /Im1 Do Q "
                    b"q 90 0 0 90 100 100 cm /Im0 Do Q"
                ),
            ),
        ),
    )

    with open_session(source) as session:
        assert len(images(session)) == 3
        session.change_image(select(session), None)

        assert len(images(session)) == 2
        assert saved_count(session, tmp_path / "result.pdf") == 2


@pytest.fixture
def pdf():
    with pikepdf.new() as document:
        yield document


@pytest.mark.parametrize(
    ("has_resources", "expected"), [(True, {"/Im0"}), (False, set())]
)
def test_a_form_without_its_own_resources_keeps_every_name(
    pdf, has_resources, expected
):
    form = pdf.make_stream(b"/Im0 Do")
    form.Subtype = Name.Form

    if has_resources:
        form.Resources = Dictionary()

    resources = Dictionary(
        XObject=Dictionary(Im0=pdf.make_stream(b""), Fm0=form)
    )

    assert (
        unused_objects(resources, ContentStreams([b"/Fm0 Do"]), lambda: None)
        == expected
    )


def test_unreadable_content_keeps_every_name(pdf):
    resources = Dictionary(XObject=Dictionary(Im1=pdf.make_stream(b"")))

    assert not unused_objects(
        resources, ContentStreams([b"/Im0 Do ("]), lambda: None
    )
