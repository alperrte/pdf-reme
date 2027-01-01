"""Düzenlemeden sonra çizilmeyen görselin verisi çıktıda kalmaz."""

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name

from pdf_reme.application.editing.images import ImageChange
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.editing.unused_objects import unused_objects
from tests.integration.editing_samples import (
    make_form,
    open_session,
    write_document,
)
from tests.integration.image_samples import (
    BLUE,
    file_bytes,
    images,
    picture_page,
    placement,
    quarters,
    select,
)

BLUE_PICTURE = quarters(BLUE, BLUE, BLUE, BLUE)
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


def unused(resources, content, annotations=None):
    return unused_objects(
        resources, ContentStreams([content]), annotations, lambda: None
    )


@pytest.mark.parametrize("kind", ["missing", "empty", "own"])
def test_a_form_may_use_the_names_of_the_page(pdf, kind):
    """Kendi `/XObject` sözlüğü olmayan formda görüntüleyiciler sayfanınkine
    bakar."""
    form = pdf.make_stream(b"/Im0 Do")
    form.Subtype = Name.Form

    if kind != "missing":
        form.Resources = Dictionary(
            {"/XObject": Dictionary(Im0=pdf.make_stream(b"other"))}
            if kind == "own"
            else {}
        )

    resources = Dictionary(
        XObject=Dictionary(
            Im0=pdf.make_stream(b""), Im1=pdf.make_stream(b""), Fm0=form
        )
    )

    assert unused(resources, b"/Fm0 Do") == (
        {"/Im0", "/Im1"} if kind == "own" else {"/Im1"}
    )


def test_patterns_glyphs_and_masks_may_use_the_names_of_the_page(pdf):
    def stream(name):
        return pdf.make_stream(b"%s Do" % name)

    resources = Dictionary(
        XObject=Dictionary(
            {f"/Im{index}": pdf.make_stream(b"") for index in range(4)}
        ),
        Pattern=Dictionary(P0=stream(b"/Im0")),
        Font=Dictionary(
            T3=Dictionary(
                Subtype=Name.Type3, CharProcs=Dictionary(a=stream(b"/Im1"))
            )
        ),
        ExtGState=Dictionary(
            G0=Dictionary(SMask=Dictionary(G=stream(b"/Im2")))
        ),
    )

    assert unused(resources, b"") == {"/Im3"}


def test_an_unreadable_form_keeps_every_name(pdf):
    form = pdf.make_stream(b"/Im0 Do (")
    form.Subtype = Name.Form
    resources = Dictionary(
        XObject=Dictionary(Im1=pdf.make_stream(b""), Fm0=form)
    )

    assert not unused(resources, b"/Fm0 Do")


@pytest.mark.parametrize("has_states", [False, True])
@pytest.mark.parametrize("is_replaced", [False, True])
def test_an_annotation_keeps_the_image_it_shares(
    tmp_path, has_states, is_replaced
):
    """Açıklamanın görünümü sayfadaki görseli adıyla çiziyor."""

    def build(pdf):
        picture_page(("Im0", quarters(), PHOTO))(pdf)
        appearance = make_form(pdf, b"100 0 0 100 0 0 cm /Im0 Do")
        appearance.BBox = Array([0, 0, 100, 100])
        pdf.pages[0].obj.Annots = Array(
            [
                Dictionary(
                    Type=Name.Annot,
                    Subtype=Name.Stamp,
                    Rect=Array([400, 100, 500, 200]),
                    F=4,
                    AP=Dictionary(
                        N=Dictionary(On=appearance)
                        if has_states
                        else appearance
                    ),
                )
            ]
        )

    source = write_document(tmp_path / "source.pdf", build)

    with open_session(source) as session:
        session.change_image(
            select(session),
            ImageChange(
                placement(session), session.load_image(file_bytes(BLUE_PICTURE))
            )
            if is_replaced
            else None,
        )
        session.save_as(tmp_path / "result.pdf")

    with pikepdf.open(tmp_path / "result.pdf") as pdf:
        assert "/Im0" in pdf.pages[0].obj.Resources.XObject


def test_unreadable_content_keeps_every_name(pdf):
    resources = Dictionary(XObject=Dictionary(Im1=pdf.make_stream(b"")))

    assert not unused(resources, b"/Im0 Do (")
