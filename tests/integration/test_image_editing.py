"""Sayfadaki görsellerin eklenmesi, taşınması, değiştirilmesi, silinmesi."""

from math import cos, radians, sin

import pytest

from pdf_reme.application.editing.images import (
    ImageAction,
    ImageChange,
    ImagePlacement,
)
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.geometry import Box, Matrix
from pdf_reme.domain.document.source import StaleReferenceError
from tests.integration.editing_samples import open_session, page_text, write_document
from tests.integration.image_samples import (
    BLUE,
    GREEN,
    RED,
    YELLOW,
    change,
    changed_box,
    color_at,
    file_bytes,
    image_data,
    images,
    is_near,
    picture_page,
    placement,
    quarters,
    render,
    select,
)

WHITE = (255, 255, 255)
PHOTO = (200, 0, 0, 200, 100, 400)


@pytest.fixture
def source(tmp_path):
    return write_document(
        tmp_path / "source.pdf", picture_page(("Im0", quarters(), PHOTO))
    )


def saved(session, tmp_path, name="result.pdf"):
    session.save_as(tmp_path / name)

    return tmp_path / name


def about_center(image, matrix):
    """Görünen kısmın ortası yerinde kalacak biçimde."""
    bounds = image.outline.bounds
    x, y = (bounds.left + bounds.right) / 2, (bounds.bottom + bounds.top) / 2

    return (
        Matrix.translation(-x, -y) @ matrix @ Matrix.translation(x, y)
    )


def test_images_are_listed_with_their_place(source):
    with open_session(source) as session:
        (image,) = images(session)

        assert image.placement == ImagePlacement(Matrix(*PHOTO))
        description = session.describe_image(select(session))
        assert (description.width, description.height) == (40, 40)
        assert not description.refusals
        assert not description.is_shared


def test_moving_changes_only_the_old_and_new_place(source, tmp_path):
    with open_session(source) as session:
        before = page_text(session)
        change(session, by=Matrix.translation(150, -200))

        assert placement(session).matrix == Matrix(200, 0, 0, 200, 250, 200)
        assert page_text(session) == before
        result = saved(session, tmp_path)

    old, new = render(source), render(result)
    assert is_near(color_at(new, 110, 590), WHITE)
    assert is_near(color_at(new, 260, 390), RED)
    assert is_near(color_at(new, 440, 210), YELLOW)
    left, bottom, right, top = changed_box(old, new)
    assert left >= 99 and bottom >= 199 and right <= 451 and top <= 601


def test_deleting_removes_one_image_and_its_command(source, tmp_path):
    with open_session(source) as session:
        session.change_image(select(session), None)

        assert not images(session)
        result = saved(session, tmp_path)

    assert is_near(color_at(render(result), 200, 500), WHITE)


def test_inserting_a_file(source, tmp_path):
    with open_session(source) as session:
        session.insert_image(
            0,
            session.load_image(file_bytes(quarters(GREEN))),
            ImagePlacement(Matrix(100, 0, 0, 80, 350, 200)),
        )

        assert [item.placement.matrix for item in images(session)] == [
            Matrix(*PHOTO),
            Matrix(100, 0, 0, 80, 350, 200),
        ]
        result = saved(session, tmp_path)

    pixels = render(result)
    assert is_near(color_at(pixels, 360, 270), GREEN)
    assert is_near(color_at(pixels, 110, 590), RED)


def test_replacing_keeps_the_place(source, tmp_path):
    with open_session(source) as session:
        session.change_image(
            select(session),
            ImageChange(
                placement(session),
                session.load_image(file_bytes(quarters(YELLOW, BLUE))),
            ),
        )
        result = saved(session, tmp_path)

    pixels = render(result)
    assert is_near(color_at(pixels, 110, 590), YELLOW)
    assert is_near(color_at(pixels, 290, 590), BLUE)
    assert len(image_data(source)) == 1


def test_cropping_hides_the_rest_and_moves_with_the_image(source, tmp_path):
    with open_session(source) as session:
        change(session, crop=Box(0, 0.5, 0.5, 1))
        assert placement(session).crop == Box(0, 0.5, 0.5, 1)
        first = saved(session, tmp_path, "crop.pdf")
        change(session, by=Matrix.translation(100, -150))
        second = saved(session, tmp_path, "moved.pdf")

    pixels = render(first)
    assert is_near(color_at(pixels, 110, 590), RED)
    assert is_near(color_at(pixels, 290, 590), WHITE)
    assert is_near(color_at(pixels, 110, 410), WHITE)
    pixels = render(second)
    assert is_near(color_at(pixels, 210, 440), RED)
    assert is_near(color_at(pixels, 110, 590), WHITE)
    assert is_near(color_at(pixels, 390, 440), WHITE)


def test_a_crop_is_undone_by_removing_it(source, tmp_path):
    with open_session(source) as session:
        change(session, crop=Box(0.25, 0.25, 0.75, 0.75))
        change(session, crop=None)

        assert placement(session) == ImagePlacement(Matrix(*PHOTO))
        result = saved(session, tmp_path)

    assert changed_box(render(source), render(result)) is None


@pytest.mark.parametrize(
    ("matrix", "low_left"),
    [
        (Matrix.scaling(-1, 1), YELLOW),
        (Matrix.scaling(1, -1), RED),
        (Matrix.rotation(90), RED),
        (Matrix.rotation(180), GREEN),
        (Matrix.rotation(270), YELLOW),
    ],
)
def test_turning_and_mirroring_about_the_center(
    source, tmp_path, matrix, low_left
):
    with open_session(source) as session:
        change(session, by=about_center(placement(session), matrix))
        result = saved(session, tmp_path)

    pixels = render(result)
    assert is_near(color_at(pixels, 110, 410), low_left)
    left, bottom, right, top = changed_box(render(source), pixels)
    assert left >= 99 and bottom >= 399 and right <= 301 and top <= 601


def test_free_rotation(source, tmp_path):
    with open_session(source) as session:
        change(
            session, by=about_center(placement(session), Matrix.rotation(30))
        )
        result = saved(session, tmp_path)

    pixels = render(result)
    turned = radians(135 + 30)
    assert is_near(
        color_at(pixels, 200 + 80 * cos(turned), 500 + 80 * sin(turned)), RED
    )


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_rotated_pages(tmp_path, rotation):
    source = write_document(
        tmp_path / "source.pdf",
        picture_page(("Im0", quarters(), PHOTO), rotation=rotation),
    )

    with open_session(source) as session:
        before = page_text(session)
        change(session, by=Matrix.translation(40, -60))
        change(session, crop=Box(0, 0, 1, 0.5))
        session.insert_image(
            0,
            session.load_image(file_bytes(quarters())),
            ImagePlacement(Matrix(100, 0, 0, 80, 350, 200)),
        )

        assert page_text(session) == before
        saved(session, tmp_path)


def test_a_selection_goes_stale_after_a_change(source):
    with open_session(source) as session:
        old = select(session)
        change(session, by=Matrix.translation(10, 10))

        for use in (
            lambda: session.describe_image(old),
            lambda: session.copy_image(old),
            lambda: session.change_image(old, None),
        ):
            with pytest.raises(StaleReferenceError):
                use()

        assert session.can_undo


@pytest.mark.parametrize(
    ("matrix", "reason"),
    [
        (Matrix(*PHOTO), EditRefusalReason.NO_CHANGE),
        (Matrix(0.5, 0, 0, 100, 50, 50), EditRefusalReason.IMAGE_TOO_SMALL),
        (Matrix(50, 50, 50, 50, 50, 50), EditRefusalReason.IMAGE_TOO_SMALL),
        (
            Matrix(200, 0, 0, 200, 590, 400),
            EditRefusalReason.PARTLY_HIDDEN,
        ),
        (Matrix(200, 0, 0, 200, 50, 700), EditRefusalReason.COVERS_TEXT),
    ],
)
def test_refused_places_change_nothing(source, matrix, reason):
    with open_session(source) as session:
        with pytest.raises(EditRefusedError) as refused:
            session.change_image(
                select(session), ImageChange(ImagePlacement(matrix))
            )

        assert reason in refused.value.reasons
        assert not session.can_undo
        assert placement(session).matrix == Matrix(*PHOTO)


def test_covering_text_needs_consent(source, tmp_path):
    moved = ImageChange(ImagePlacement(Matrix(200, 0, 0, 200, 50, 600)))

    with open_session(source) as session:
        before = page_text(session)

        with pytest.raises(EditRefusedError) as refused:
            session.preview_image(select(session), moved)

        assert refused.value.reasons == {EditRefusalReason.COVERS_TEXT}
        session.change_image(select(session), moved, allows_covering=True)
        assert page_text(session) == before
        saved(session, tmp_path)


def test_covering_another_image_needs_consent(tmp_path):
    source = write_document(
        tmp_path / "source.pdf",
        picture_page(
            ("Im0", quarters(), PHOTO),
            ("Im1", quarters(GREEN), (200, 0, 0, 200, 340, 400)),
        ),
    )

    with open_session(source) as session:
        with pytest.raises(EditRefusedError) as refused:
            change(session, 1, by=Matrix.translation(-190, 0))

        assert refused.value.reasons == {EditRefusalReason.COVERS_IMAGE}
        change(session, 1, by=Matrix.translation(-190, 0), allows_covering=True)
        saved(session, tmp_path)


def test_a_copy_shares_the_data(source, tmp_path):
    with open_session(source) as session:
        copied = session.copy_image(select(session))
        session.insert_image(
            0,
            copied,
            ImagePlacement(
                copied.placement.matrix @ Matrix.translation(220, 0)
            ),
        )

        assert session.describe_image(select(session, 1)).is_shared
        result = saved(session, tmp_path)

    assert is_near(color_at(render(result), 330, 590), RED)
    assert len(set(image_data(result).values())) == 1


def test_undo_and_redo(source, tmp_path):
    with open_session(source) as session:
        change(session, by=Matrix.translation(150, -200))
        moved = placement(session)
        session.change_image(select(session), None)
        session.undo()
        assert placement(session) == moved
        session.undo()
        assert placement(session).matrix == Matrix(*PHOTO)
        session.redo()
        assert placement(session) == moved
        session.undo()
        change(session, crop=Box(0, 0, 0.5, 1))
        assert not session.can_redo


def test_growth_stays_small_when_an_image_is_changed_repeatedly(
    source, tmp_path
):
    """Her taşıma yeni görsel kopyası veya sarmal eklemez."""
    with open_session(source) as session:
        sizes = []

        for step in range(12):
            change(
                session,
                by=Matrix.translation(5 if step % 2 else -5, 3),
            )

            if step in (1, 11):
                sizes.append(
                    saved(session, tmp_path, f"{step}.pdf").stat().st_size
                )

    assert sizes[1] - sizes[0] < 60


def test_every_action_is_offered_for_a_plain_image(source):
    with open_session(source) as session:
        description = session.describe_image(select(session))

        assert all(map(description.allows, ImageAction))
