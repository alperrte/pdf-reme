"""Metin, görsel ve sayfa işlemlerinin aynı oturumda birlikte kullanımı."""

import pikepdf
import pytest

from pdf_reme.application.editing.images import ImageChange, ImagePlacement
from pdf_reme.application.editing.new_text import (
    FontFamily,
    NewText,
    TextFormat,
)
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.domain.document.geometry import Box, Matrix, Point
from pdf_reme.domain.document.text import Color, ColorSpace
from tests.integration.editing_samples import (
    find,
    open_session,
    page_text,
    write_document,
)
from tests.integration.image_samples import (
    BLUE,
    FOOTER,
    RED,
    TITLE,
    change,
    changed_box,
    color_at,
    file_bytes,
    images,
    is_near,
    picture_page,
    placement,
    quarters,
    render,
    select,
)

NOTE = NewText(
    "Eklenen not",
    Point(80, 300),
    FontFamily.SERIF,
    14,
    Color(ColorSpace.RGB, (0, 0, 0)),
)
NEW_PLACE = ImagePlacement(Matrix(120, 0, 0, 120, 380, 200))


@pytest.fixture
def source(tmp_path):
    page = picture_page(("Im0", quarters(), (200, 0, 0, 200, 100, 400)))

    return write_document(tmp_path / "source.pdf", page, page, page)


def state(session):
    """Kullanıcının gördüğü her şey."""
    return [
        (
            page,
            page_text(session, page),
            tuple(image.placement for image in images(session, page)),
            session.page(page).content.geometry.rotation,
        )
        for page in session.order
    ]


def test_every_kind_of_step_in_one_history(source, tmp_path):
    with open_session(source) as session:
        first, second, third = session.order
        picture = session.load_image(file_bytes(quarters(BLUE)))
        copied = []

        def duplicate():
            copied[:] = session.duplicate_pages([second])

        steps = [
            lambda: session.replace(
                find(session, TITLE, page=first),
                "Yıllık faaliyet özeti",
                policy=FontPolicy.ALLOW_SUBSTITUTE,
            ),
            lambda: change(session, by=Matrix.translation(60, -40)),
            lambda: session.rotate_pages([second], 90),
            lambda: session.insert_image(second, picture, NEW_PLACE),
            lambda: change(
                session, 1, second, by=Matrix(0.8, 0, 0, 0.8, 70, 40)
            ),
            lambda: session.delete(find(session, "altı", page=first)),
            lambda: change(session, crop=Box(0.25, 0.25, 1, 1)),
            duplicate,
            lambda: session.change_image(
                select(session, 0, copied[0]),
                ImageChange(placement(session, 0, copied[0]), picture),
            ),
            lambda: session.delete_pages([third]),
        ]
        states = [state(session)]

        for step in steps:
            step()
            states.append(state(session))

        for expected in reversed(states[:-1]):
            session.undo()
            assert state(session) == expected

        assert not session.can_undo

        for expected in states[1:]:
            session.redo()
            assert state(session) == expected

        session.undo()
        session.undo()
        session.redo()
        session.redo()
        result = tmp_path / "result.pdf"
        session.save_as(result)

    with open_session(result) as session:
        assert session.page_count == 3
        assert [entry[1:] for entry in state(session)] == [
            (entry[1], entry[2], entry[3]) for entry in states[-1]
        ]

    # Kopyadaki görsel değişti, kopyalanan sayfadaki kaldı. 90° dönmüş
    # sayfada kullanıcı uzayının sol üstü ekranda sağ üsttedir.
    for page, color in ((1, RED), (2, BLUE)):
        pixels = render(result, page)
        assert is_near(tuple(pixels[110, 590]), color)


def test_an_image_changes_under_added_text(source, tmp_path):
    """Sonradan eklenen yazı, altındaki görsel değişince aynen kalır."""
    with open_session(source) as session:
        session.set_added_texts(0, (NOTE,))
        placed = session.added_texts(0)
        change(session, by=Matrix.translation(60, 0))
        session.insert_image(
            0, session.load_image(file_bytes(quarters())), NEW_PLACE
        )
        change(session, 1, crop=Box(0, 0, 0.5, 1))
        session.change_image(select(session), None)

        assert session.added_texts(0) == placed
        assert "Eklenen not" in page_text(session)
        session.set_added_texts(0, ())
        assert len(images(session)) == 1
        assert "Eklenen not" not in page_text(session)
        session.undo()
        session.save_as(tmp_path / "result.pdf")

    with open_session(tmp_path / "result.pdf") as session:
        assert {TITLE, "Eklenen not", FOOTER} == set(
            page_text(session).splitlines()
        )


def test_text_edits_leave_changed_images_alone(source, tmp_path):
    with open_session(source) as session:
        change(session, crop=Box(0, 0.5, 0.5, 1))
        session.save_as(tmp_path / "before.pdf")
        session.replace(
            find(session, FOOTER), "Kısa not", policy=FontPolicy.ALLOW_SUBSTITUTE
        )
        session.save_as(tmp_path / "after.pdf")

    _, bottom, _, top = changed_box(
        render(tmp_path / "before.pdf"), render(tmp_path / "after.pdf")
    )
    assert bottom > 40 and top < 90


def test_undone_images_are_not_saved(source, tmp_path):
    with open_session(source) as session:
        session.insert_image(
            0, session.load_image(file_bytes(quarters(BLUE))), NEW_PLACE
        )
        session.undo()
        change(session, 0, 1, by=Matrix.translation(10, 0))
        session.save_as(tmp_path / "result.pdf")

    pixels = render(tmp_path / "result.pdf")
    assert is_near(color_at(pixels, 390, 310), (255, 255, 255))

    with pikepdf.open(tmp_path / "result.pdf") as pdf:
        pictures = [
            item
            for item in pdf.objects
            if isinstance(item, pikepdf.Stream)
            and item.get("/Subtype") == "/Image"
        ]
        # Kaynakta her sayfanın kendi görseli var.
        assert len(pictures) == 3



def test_repeated_font_changes_do_not_embed_the_font_again(
    source, tmp_path
):
    sizes = []

    with open_session(source) as session:
        for step in range(8):
            session.replace(
                find(session, FOOTER),
                FOOTER,
                policy=FontPolicy.ALLOW_SUBSTITUTE,
                format=TextFormat(family=(FontFamily.SERIF, FontFamily.SANS)[step % 2]),
            )

            if step in (1, 7):
                target = tmp_path / f"{step}.pdf"
                session.save_as(target)
                sizes.append(target.stat().st_size)

    assert sizes[1] - sizes[0] < 400
