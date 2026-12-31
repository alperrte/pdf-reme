"""Sayfa işlemlerinin kaydedilen dosyadaki sonucu."""

from random import Random

import pikepdf
import pytest
from editing_samples import edit_pages, open_session
from pikepdf import Array, Name, Object, String
from pypdf import PdfReader, PdfWriter

from pdf_reme.application.editing.pages import (
    PageEditError,
    PageEditReason,
)

HEIGHT = 842


@pytest.fixture
def source(tmp_path):
    return make_pdf(tmp_path / "kaynak.pdf", [101, 102, 103, 104])


@pytest.fixture
def target(tmp_path):
    return tmp_path / "sonuc.pdf"


def make_pdf(path, widths):
    writer = PdfWriter()

    for width in widths:
        writer.add_blank_page(width=width, height=HEIGHT)

    writer.write(path)

    return path


def widths_of(path):
    return [round(page.mediabox.width) for page in PdfReader(path).pages]


def angles_of(path):
    return [page.rotation for page in PdfReader(path).pages]


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (lambda s, p: s.move_pages([p[3]], 0), [104, 101, 102, 103]),
        (lambda s, p: s.move_pages([p[0]], 3), [102, 103, 104, 101]),
        (lambda s, p: s.move_pages([p[3], p[1]], 0), [102, 104, 101, 103]),
        (lambda s, p: s.delete_pages([p[1], p[3]]), [101, 103]),
        (lambda s, p: s.delete_pages([p[1], p[1]]), [101, 103, 104]),
        (
            lambda s, p: s.duplicate_pages([p[0], p[2]]),
            [101, 101, 102, 103, 103, 104],
        ),
        (lambda s, p: s.insert_blank_page(0), [101, 101, 102, 103, 104]),
        (lambda s, p: s.insert_blank_page(4), [101, 102, 103, 104, 104]),
    ],
)
def test_the_saved_pages_are_the_edited_pages(source, target, edit, expected):
    before = source.read_bytes()

    edit_pages(source, target, edit)

    assert widths_of(target) == expected
    assert source.read_bytes() == before


@pytest.mark.parametrize("position", [0, 2, 4])
def test_pages_of_another_pdf_are_inserted(tmp_path, source, target, position):
    other = make_pdf(tmp_path / "diger.pdf", [201, 202, 203])
    before = other.read_bytes()

    edit_pages(
        source,
        target,
        lambda session, _: session.insert_pages(other, [2, 0], position),
    )

    expected = [101, 102, 103, 104]
    expected[position:position] = [203, 201]
    assert widths_of(target) == expected
    assert other.read_bytes() == before


@pytest.mark.parametrize(
    ("degrees", "angle"), [(90, 90), (-90, 270), (180, 180), (450, 90)]
)
def test_only_the_chosen_pages_turn(source, target, degrees, angle):
    edit_pages(
        source,
        target,
        lambda session, pages: session.rotate_pages(
            [pages[0], pages[2]], degrees
        ),
    )

    assert angles_of(target) == [angle, 0, angle, 0]


def test_turns_add_up_and_a_full_turn_changes_nothing(source, target):
    def turn_twice(session, pages):
        session.rotate_pages([pages[0]], 90)
        session.rotate_pages([pages[0]], 180)
        session.rotate_pages([pages[1]], 360)

    edit_pages(source, target, turn_twice)

    assert angles_of(target) == [270, 0, 0, 0]


@pytest.mark.parametrize(
    ("entry", "angle"),
    [
        (Name.Bozuk, 90),
        (Array([90]), 90),
        (String("90"), 90),
        (45, 90),
        (Object.parse(b"90.5"), 180),
        (-90, 0),
        (450, 180),
    ],
)
def test_a_page_with_a_broken_angle_turns_as_it_is_shown(
    source, target, entry, angle
):
    with pikepdf.open(source, allow_overwriting_input=True) as pdf:
        pdf.pages[1].obj.Rotate = entry
        pdf.save(source)

    edit_pages(
        source, target, lambda session, pages: session.rotate_pages(pages, 90)
    )

    assert angles_of(target) == [90, angle, 90, 90]


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (lambda s, p: s.move_pages([], 0), PageEditReason.NO_PAGES),
        (lambda s, p: s.delete_pages([]), PageEditReason.NO_PAGES),
        (lambda s, p: s.duplicate_pages([]), PageEditReason.NO_PAGES),
        (lambda s, p: s.rotate_pages([], 90), PageEditReason.NO_PAGES),
        (lambda s, p: s.delete_pages([99]), PageEditReason.UNKNOWN_PAGE),
        (lambda s, p: s.rotate_pages([99], 90), PageEditReason.UNKNOWN_PAGE),
        (lambda s, p: s.duplicate_pages([99]), PageEditReason.UNKNOWN_PAGE),
        (lambda s, p: s.move_pages([99], 0), PageEditReason.UNKNOWN_PAGE),
        (lambda s, p: s.delete_pages(p), PageEditReason.ALL_PAGES),
        (lambda s, p: s.rotate_pages(p, 45), PageEditReason.INVALID_ANGLE),
        (lambda s, p: s.move_pages(p[:1], 4), PageEditReason.INVALID_POSITION),
        (lambda s, p: s.insert_blank_page(5), PageEditReason.INVALID_POSITION),
        (lambda s, p: s.insert_blank_page(-1), PageEditReason.INVALID_POSITION),
    ],
)
def test_an_impossible_operation_changes_nothing(source, edit, reason):
    with open_session(source) as session:
        pages = session.order

        with pytest.raises(PageEditError) as error:
            edit(session, pages)

        assert error.value.reason == reason
        assert session.order == pages
        assert not session.has_unsaved_changes


@pytest.mark.parametrize("indexes", [[], [3], [-1]])
def test_missing_pages_of_another_pdf_are_not_inserted(
    tmp_path, source, indexes
):
    other = make_pdf(tmp_path / "diger.pdf", [201, 202, 203])

    with open_session(source) as session:
        with pytest.raises(PageEditError):
            session.insert_pages(other, indexes, 0)

        assert not session.has_unsaved_changes


def test_random_moves_never_lose_or_repeat_a_page(source, target):
    random = Random(7)

    def shuffle(session, pages):
        for _ in range(40):
            chosen = random.sample(pages, random.randint(1, 3))
            session.move_pages(
                chosen, random.randint(0, len(pages) - len(chosen))
            )

        assert sorted(session.order) == sorted(pages)

    edit_pages(source, target, shuffle)

    assert sorted(widths_of(target)) == [101, 102, 103, 104]


def test_the_source_is_never_the_target(source):
    before = source.read_bytes()

    with open_session(source) as session:
        session.rotate_pages(session.order[:1], 90)

        with pytest.raises((FileExistsError, ValueError)):
            session.save_as(source)

    assert source.read_bytes() == before
