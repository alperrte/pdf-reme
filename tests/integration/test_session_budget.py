"""Ulaşılamayan geçmiş adımlarının verisi oturumun sınırından düşer;
ulaşılabilenlerinki kalır."""

import gc

import numpy as np
import pikepdf
import pytest
from PIL import Image

from pdf_reme.application.editing import session as session_module
from pdf_reme.application.editing.images import ImageChange, ImagePlacement
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.geometry import Matrix
from pdf_reme.infrastructure.pdf.editing import working_document
from tests.integration.editing_samples import (
    find,
    open_session,
    text_page,
    write_document,
)
from tests.integration.image_samples import (
    file_bytes,
    images,
    picture_page,
    select,
)

SIDE = 100
# Sıkışmayan bir görselin yaklaşık yeri.
IMAGE_BYTES = SIDE * SIDE * 3
# Bir görsele yeter, ikisine yetmez.
ONE_IMAGE = IMAGE_BYTES * 3 // 2
PLACE = ImagePlacement(Matrix(200, 0, 0, 200, 100, 400))


def noise(seed):
    return Image.fromarray(
        np.random.default_rng(seed).integers(
            0, 256, (SIDE, SIDE, 3), np.uint8
        )
    )


def insert(session, seed, page=0):
    session.insert_image(
        page, session.load_image(file_bytes(noise(seed))), PLACE
    )


def saved_images(session, path):
    session.save_as(path)

    with pikepdf.open(path) as pdf:
        return [
            item.read_bytes()
            for page in pdf.pages
            for item in page.obj.Resources.get("/XObject", {}).values()
        ]


def is_full(action):
    with pytest.raises(EditRefusedError) as refused:
        action()

    return refused.value.reasons == {EditRefusalReason.SESSION_FULL}


@pytest.fixture
def source(tmp_path):
    return write_document(
        tmp_path / "belge.pdf", picture_page(), text_page("kedi")
    )


@pytest.fixture
def session(source, monkeypatch):
    monkeypatch.setattr(working_document, "_NEW_OBJECT_BYTES", ONE_IMAGE)

    with open_session(source) as opened:
        yield opened


def test_a_new_edit_takes_the_room_of_what_was_undone(session, tmp_path):
    for seed in range(4):
        insert(session, seed)
        session.undo()

    insert(session, 9)
    assert is_full(lambda: insert(session, 10))

    # Kalan adımın verisi yerindedir.
    session.undo()
    session.redo()
    assert saved_images(session, tmp_path / "sonuc.pdf") == [
        noise(9).tobytes()
    ]


def test_what_was_undone_can_be_redone(session, tmp_path):
    insert(session, 1)
    session.undo()

    # Önizleme ve sayfa okuma yinelenecek adımın verisini atmaz.
    image = session.load_image(file_bytes(noise(2)))
    session.preview_new_image(0, image, PLACE)
    session.page(0)
    assert session.can_redo
    session.redo()

    assert saved_images(session, tmp_path / "sonuc.pdf") == [
        noise(1).tobytes()
    ]


def test_a_refused_edit_keeps_what_was_undone(session, tmp_path):
    insert(session, 1)
    session.undo()
    big = Image.fromarray(
        np.random.default_rng(5).integers(0, 256, (200, 200, 3), np.uint8)
    )
    image = session.load_image(file_bytes(big))

    assert is_full(lambda: session.insert_image(0, image, PLACE))
    session.redo()
    assert saved_images(session, tmp_path / "sonuc.pdf") == [
        noise(1).tobytes()
    ]


def test_the_previewed_edit_is_the_one_applied(session, tmp_path):
    insert(session, 1)
    session.undo()
    image = session.load_image(file_bytes(noise(2)))
    session.preview_new_image(0, image, PLACE)
    session.insert_image(0, image, PLACE)

    assert not session.can_redo
    assert saved_images(session, tmp_path / "sonuc.pdf") == [
        noise(2).tobytes()
    ]
    # Atılan görselin yeri, aynı görsel yeniden eklenirken de kullanılır.
    session.undo()
    insert(session, 1)
    assert saved_images(session, tmp_path / "ikinci.pdf") == [
        noise(1).tobytes()
    ]


def test_text_edits_use_the_room_too(session):
    insert(session, 1)
    session.undo()
    session.redo()
    session.undo()
    session.replace(find(session, "kedi", page=1), "deki")
    insert(session, 2)

    assert is_full(lambda: insert(session, 3))


def test_steps_beyond_the_history_limit_are_released(source, monkeypatch):
    monkeypatch.setattr(session_module, "_HISTORY_LIMIT", 2)
    monkeypatch.setattr(working_document, "_NEW_OBJECT_BYTES", ONE_IMAGE)

    with open_session(source) as session:
        insert(session, 1)
        session.change_image(select(session), None)
        assert is_full(lambda: insert(session, 2))
        # Ekleme adımı düşse de silmeden önceki hal geri alınabilir.
        session.rotate_pages([1], 90)
        assert is_full(lambda: insert(session, 2))
        session.rotate_pages([1], 90)
        insert(session, 2)
        assert len(images(session)) == 1


def test_a_page_that_is_gone_keeps_nothing(session):
    """Eklenen sayfa geri alınıp unutulunca üstündeki görsel de bırakılır."""
    page = session.insert_blank_page(2)
    insert(session, 1, page)
    session.undo()
    session.undo()
    session.rotate_pages([0], 90)
    insert(session, 2)

    assert len(images(session)) == 1


def test_discarding_everything_empties_the_budget(session):
    for seed in range(3):
        insert(session, seed)
        session.discard_changes()

    assert not images(session)


def test_a_copied_image_outlives_its_step(session, tmp_path):
    """Panodaki görsel, çıktığı ekleme unutulsa da yapıştırılabilir."""
    insert(session, 1)
    copy = session.copy_image(select(session))
    session.undo()
    session.rotate_pages([1], 90)
    assert is_full(lambda: insert(session, 2))
    session.insert_image(0, copy, PLACE)
    assert saved_images(session, tmp_path / "sonuc.pdf") == [
        noise(1).tobytes()
    ]

    # Kopya da bırakılınca yeri boşalır.
    session.undo()
    del copy
    gc.collect()
    session.rotate_pages([1], 90)
    insert(session, 2)


def test_a_closed_document_gives_its_room_back(session, tmp_path):
    other = write_document(
        tmp_path / "ikinci.pdf", picture_page(("Im0", noise(7), (200, 0, 0, 200, 100, 400)))
    )
    (page,) = session.insert_pages(other, [0], 2)
    session.change_image(
        select(session, page=page),
        ImageChange(PLACE, session.load_image(file_bytes(noise(8)))),
    )
    assert is_full(lambda: insert(session, 1))
    session.discard_changes()
    insert(session, 1)


def test_many_undone_edits_do_not_fill_the_session(session):
    for seed in range(50):
        insert(session, seed)
        session.undo()

    insert(session, 99)
    assert len(images(session)) == 1
