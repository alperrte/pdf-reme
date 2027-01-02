"""Uzun ve karma bir oturumda belge, geçmiş ve geçici dosyalar tutarlı kalır."""

import tempfile
from random import Random

import pytest
from editing_samples import find, open_session, page_text, write_document
from image_samples import (
    change,
    file_bytes,
    images,
    picture_page,
    quarters,
)

from pdf_reme.application.editing.images import ImagePlacement
from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.domain.document.geometry import Matrix

OPERATIONS = 220
MAX_PAGES = 9
WORDS = ("elma", "armut", "kiraz")


@pytest.fixture
def temporary(tmp_path, monkeypatch):
    folder = tmp_path / "gecici"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))

    return folder


@pytest.fixture
def source(tmp_path):
    return write_document(
        tmp_path / "belge.pdf",
        *[
            picture_page(
                ("Im0", quarters(), (200, 0, 0, 150, 100, 400)),
                lines=((740, f"{word} bir iki"), (700, " ".join(WORDS))),
            )
            for word in (*WORDS, "elma")
        ],
    )


def _snapshot(session):
    """Kullanıcının gördüğü her şey, sayfa sırasıyla."""
    return [
        (
            page,
            page_text(session, page),
            session.page(page).content.geometry.rotation,
            [item.placement.matrix for item in images(session, page)],
        )
        for page in session.order
    ]


class _Editor:
    """Rastgele ama yinelenebilir işlemler; her biri tek geçmiş adımıdır."""

    def __init__(self, session, seed):
        self.session = session
        self.random = Random(seed)
        self.picture = session.load_image(file_bytes(quarters(size=40)))

    def apply(self):
        actions = [
            self.replace,
            self.move_image,
            self.insert_image,
            self.rotate,
            self.move,
            self.add,
            self.delete,
        ]

        while not self._try(self.random.choice(actions)):
            pass

    def _try(self, action):
        before = _snapshot(self.session)

        try:
            return action()
        except EditRefusedError:
            # Örneğin başka görseli örten yer; reddedilen iş iz bırakmaz.
            assert _snapshot(self.session) == before

            return False

    def _page(self):
        return self.random.choice(self.session.order)

    def replace(self):
        page = self._page()
        words = [w for w in WORDS if w in page_text(self.session, page)]

        if not words:
            return False

        old = self.random.choice(words)
        new = self.random.choice([word for word in WORDS if word != old])
        self.session.replace(find(self.session, old, page=page), new)

        return True

    def move_image(self):
        page = self._page()

        if not images(self.session, page):
            return False

        step = self.random.choice((-6, 6))
        change(self.session, 0, page, by=Matrix.translation(step, step))

        return True

    def insert_image(self):
        page = self._page()

        if len(images(self.session, page)) > 2:
            return False

        self.session.insert_image(
            page,
            self.picture,
            ImagePlacement(
                Matrix(40, 0, 0, 30, self.random.randint(50, 400), 150)
            ),
        )

        return True

    def rotate(self):
        self.session.rotate_pages([self._page()], 90)

        return True

    def move(self):
        before = self.session.order
        self.session.move_pages(
            [self._page()], self.random.randrange(len(before))
        )

        return self.session.order != before

    def add(self):
        if self.session.page_count >= MAX_PAGES:
            return False

        if self.random.random() < 0.7:
            self.session.duplicate_pages([self._page()])
        else:
            self.session.insert_blank_page(0)

        return True

    def delete(self):
        if self.session.page_count < 3:
            return False

        self.session.delete_pages([self._page()])

        return True


@pytest.mark.parametrize("seed", [3, 11])
def test_a_long_mixed_session_stays_consistent(
    source, tmp_path, temporary, seed
):
    original = source.read_bytes()
    target = tmp_path / "sonuc.pdf"

    with open_session(source) as session:
        editor = _Editor(session, seed)
        history, position = [_snapshot(session)], 0

        for _ in range(OPERATIONS):
            turn = editor.random.random()

            if turn < 0.25 and position:
                session.undo()
                position -= 1
            elif turn < 0.4 and position < len(history) - 1:
                session.redo()
                position += 1
            else:
                editor.apply()
                position += 1
                history[position:] = [_snapshot(session)]

            assert _snapshot(session) == history[position]

        # Geçici dosya sayısı işlem sayısıyla değil, sayfalarla sınırlıdır.
        files = [path for path in temporary.rglob("*") if path.is_file()]
        assert len(files) < OPERATIONS / 2

        while session.can_undo:
            session.undo()
            position -= 1
            assert _snapshot(session) == history[position]

        assert position == 0 and not session.has_unsaved_changes

        while session.can_redo:
            session.redo()
            position += 1

        final = _snapshot(session)
        assert final == history[position] == history[-1]
        session.save_as(target)

    assert list(temporary.iterdir()) == []
    assert source.read_bytes() == original

    with open_session(target) as saved:
        assert [page[1:] for page in _snapshot(saved)] == [
            page[1:] for page in final
        ]
