"""Sayfa ve metin işlemlerinin tek oturumda, tek geçmişle çalışması."""

from dataclasses import replace

import pikepdf
import pytest
from editing_samples import (
    add_page,
    content_bytes,
    core_font,
    find,
    make_form,
    open_session,
    page_text,
    text_page,
    write_document,
)
from pikepdf import Array, Dictionary, Name, Stream
from pypdf import PdfReader

from pdf_reme.application.editing.new_text import FontFamily, NewText
from pdf_reme.application.editing.pages import (
    PageEditError,
    PageEditReason,
    PageKind,
)
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.domain.document.geometry import Point
from pdf_reme.domain.document.refusal import (
    DocumentRefusalReason,
    DocumentRefusedError,
)
from pdf_reme.domain.document.source import StaleReferenceError
from pdf_reme.domain.document.text import Color, ColorSpace

_SUBSTITUTE = FontPolicy.ALLOW_SUBSTITUTE
_NOTE = NewText(
    "Eklenen not",
    Point(80, 300),
    FontFamily.SERIF,
    14,
    Color(ColorSpace.RGB, (0, 0, 0)),
)


def _numbered(count, label="Sayfa"):
    return [
        text_page(f"{label} {number}", "ortak satır metni")
        for number in range(1, count + 1)
    ]


@pytest.fixture
def source(tmp_path):
    return write_document(tmp_path / "kaynak.pdf", *_numbered(10))


@pytest.fixture
def other(tmp_path):
    return write_document(tmp_path / "ek.pdf", *_numbered(3, "Ek"))


def _titles(path):
    """Her sayfanın ilk satırı; sayfa boşsa boş metin."""
    return [
        (page.extract_text().splitlines() or [""])[0].strip()
        for page in PdfReader(path).pages
    ]


def _save(session, path):
    session.save_as(path)

    return path


def _reason(call):
    with pytest.raises(PageEditError) as caught:
        call()

    return caught.value.reason


def test_page_and_text_operations_share_one_session(source, other, tmp_path):
    before = source.read_bytes(), other.read_bytes()

    with open_session(source) as session:
        session.move_pages([2], 0)
        assert session.order[:3] == (2, 0, 1)
        session.rotate_pages([session.order[1]], 90)
        session.replace(
            find(session, "Sayfa 3", page=2), "Başlık", policy=_SUBSTITUTE
        )
        session.delete(find(session, "ortak", page=1))
        session.set_added_texts(3, [_NOTE])
        (inserted,) = session.insert_pages(other, [1], 5)
        (copy,) = session.duplicate_pages([4])
        session.replace(
            find(session, "Sayfa 5", page=copy), "Kopya", policy=_SUBSTITUTE
        )
        session.delete_pages([9])

        for _ in range(4):
            assert session.undo()

        assert session.page_count == 10
        assert inserted not in session.order

        for _ in range(4):
            assert session.redo()

        assert not session.can_redo
        assert session.order == (2, 0, 1, 3, 4, copy, inserted, 5, 6, 7, 8)
        target = _save(session, tmp_path / "sonuç.pdf")
        assert not session.has_unsaved_changes

    assert (source.read_bytes(), other.read_bytes()) == before
    assert _titles(target) == [
        "Başlık",
        "Sayfa 1",
        "Sayfa 2",
        "Sayfa 4",
        "Sayfa 5",
        "Kopya",
        "Ek 2",
        "Sayfa 6",
        "Sayfa 7",
        "Sayfa 8",
        "Sayfa 9",
    ]
    pages = PdfReader(target).pages
    assert [page.rotation for page in pages] == [0, 90, *[0] * 9]
    assert "ortak" not in pages[2].extract_text()
    assert "satır metni" in pages[2].extract_text()
    assert _NOTE.text in pages[3].extract_text()

    with open_session(target) as reopened:
        assert reopened.page_count == 11
        assert reopened.text_restriction is None
        assert "Başlık" in page_text(reopened)


def test_everything_undone_is_the_source_again(source, other, tmp_path):
    with open_session(source) as session:
        session.replace(find(session, "Sayfa 1"), "Yaprak", policy=_SUBSTITUTE)
        session.rotate_pages(session.order, 270)
        session.duplicate_pages([0, 3])
        session.insert_pages(other, [0, 2], 0)
        session.insert_blank_page(2)
        session.move_pages([1, 5], 0)
        session.delete_pages([2, 4])

        while session.undo():
            pass

        assert session.order == tuple(range(10))
        assert not session.has_unsaved_changes
        target = _save(session, tmp_path / "geri.pdf")

    assert content_bytes(target) == content_bytes(source)
    assert all(page.rotation == 0 for page in PdfReader(target).pages)


def test_a_new_operation_of_another_kind_clears_redo(source):
    with open_session(source) as session:
        session.replace(find(session, "Sayfa 1"), "Yaprak", policy=_SUBSTITUTE)
        session.undo()
        assert session.can_redo
        session.rotate_pages([4], 90)
        assert not session.can_redo


def test_saving_is_remembered_across_page_and_text_steps(source, tmp_path):
    with open_session(source) as session:
        session.move_pages([0], 1)
        session.replace(find(session, "Sayfa 1"), "Yaprak", policy=_SUBSTITUTE)
        _save(session, tmp_path / "bir.pdf")
        session.undo()
        assert session.has_unsaved_changes
        session.redo()
        assert not session.has_unsaved_changes


def test_page_identity_survives_moves_and_a_selection_stays_valid(source):
    with open_session(source) as session:
        selection = find(session, "Sayfa 4", page=3)
        session.move_pages([3], 9)
        assert session.order[-1] == 3
        origin = session.describe(3).origin
        assert (origin.kind, origin.source_page) == (PageKind.ORIGINAL, 4)
        # Taşımak sayfanın içeriğini değiştirmez.
        session.replace(selection, "Yaprak", policy=_SUBSTITUTE)
        assert "Yaprak" in page_text(session, 3)
        assert "Sayfa 1" in page_text(session, 0)


def test_a_selection_from_a_removed_or_turned_page_is_refused(source):
    with open_session(source) as session:
        deleted = find(session, "Sayfa", page=1)
        turned = find(session, "Sayfa", page=2)
        session.delete_pages([1])
        session.rotate_pages([2], 90)

        for selection in (deleted, turned):
            with pytest.raises(StaleReferenceError):
                session.replace(selection, "x", policy=_SUBSTITUTE)


def test_copies_change_independently(source, tmp_path):
    with open_session(source) as session:
        (first,) = session.duplicate_pages([0])
        (second,) = session.duplicate_pages([first])
        session.replace(
            find(session, "Sayfa 1", page=first), "Kopya", policy=_SUBSTITUTE
        )
        session.rotate_pages([second], 180)
        session.replace(
            find(session, "Sayfa 1", page=0), "Asıl", policy=_SUBSTITUTE
        )
        origin = session.describe(second).origin
        assert (origin.kind, origin.source_page) == (PageKind.DUPLICATE, 1)
        target = _save(session, tmp_path / "kopya.pdf")

    assert _titles(target)[:4] == ["Asıl", "Kopya", "Sayfa 1", "Sayfa 2"]
    assert [page.rotation for page in PdfReader(target).pages][:3] == [
        0,
        0,
        180,
    ]


def test_a_shared_form_changes_only_on_the_edited_page(tmp_path):
    def build(pdf):
        form = make_form(
            pdf,
            b"BT /F1 14 Tf 60 700 Td (Shared heading) Tj ET",
            Resources=Dictionary(Font=Dictionary(F1=core_font())),
        )

        for _ in range(2):
            add_page(pdf, b"/X0 Do", xobjects={"X0": form}, F1=core_font())

    source = write_document(tmp_path / "ortak.pdf", build)

    with open_session(source) as session:
        (copy,) = session.duplicate_pages([0])
        session.replace(
            find(session, "heading", page=copy), "title", policy=_SUBSTITUTE
        )
        target = _save(session, tmp_path / "yeni.pdf")

    assert _titles(target) == [
        "Shared heading",
        "Shared title",
        "Shared heading",
    ]


def test_text_on_an_inserted_page_is_edited(source, other, tmp_path):
    with open_session(source) as session:
        first, second = session.insert_pages(other, [2, 0], 1)
        described = session.describe(first)
        assert described.origin.kind is PageKind.INSERTED
        assert described.origin.source_page == 3
        assert described.origin.source_name == other.name
        session.replace(
            find(session, "Ek 1", page=second), "Yeni", policy=_SUBSTITUTE
        )
        target = _save(session, tmp_path / "karma.pdf")

    assert _titles(target)[:4] == ["Sayfa 1", "Ek 3", "Yeni", "Sayfa 2"]


def test_a_foreign_file_may_be_inserted_twice(source, other, tmp_path):
    with open_session(source) as session:
        session.insert_pages(other, [0], 0)
        session.insert_pages(other, [0], 0)
        session.undo()
        target = _save(session, tmp_path / "iki.pdf")

    assert _titles(target)[:2] == ["Ek 1", "Sayfa 1"]


@pytest.mark.parametrize(
    ("builder", "reason"),
    [
        (lambda path: path.write_bytes(b"not a pdf"), "SOURCE_UNREADABLE"),
        (
            lambda path: _encrypted(path),
            "SOURCE_ENCRYPTED",
        ),
    ],
)
def test_an_unusable_foreign_file_changes_nothing(
    source, tmp_path, builder, reason
):
    path = tmp_path / "ek.pdf"
    builder(path)

    with open_session(source) as session:
        assert (
            _reason(lambda: session.insert_pages(path, [0], 0))
            is PageEditReason[reason]
        )
        assert session.order == tuple(range(10))
        assert not session.can_undo


def _encrypted(path):
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.save(path, encryption=pikepdf.Encryption(owner="a", user="b"))


def test_invalid_page_operations_leave_no_step(source, other):
    with open_session(source) as session:
        for call, reason in (
            (lambda: session.delete_pages(range(10)), "ALL_PAGES"),
            (lambda: session.delete_pages([]), "NO_PAGES"),
            (lambda: session.rotate_pages([99], 90), "UNKNOWN_PAGE"),
            (lambda: session.rotate_pages([0], 45), "INVALID_ANGLE"),
            (lambda: session.move_pages([0], 10), "INVALID_POSITION"),
            (lambda: session.insert_blank_page(-1), "INVALID_POSITION"),
            (lambda: session.insert_pages(other, [9], 0), "SOURCE_PAGE"),
        ):
            assert _reason(call) is PageEditReason[reason]

        # Yerinde kalan veya tam tur dönen sayfa değişmemiştir.
        session.move_pages([0], 0)
        session.rotate_pages([0], 360)
        assert not session.can_undo


def test_a_blank_page_matches_the_visible_size_of_its_neighbour(
    tmp_path,
):
    def build(pdf):
        page = add_page(pdf, b"", F1=core_font())
        page.CropBox = Array([0, 0, 200, 300])
        page.Rotate = 90

    source = write_document(tmp_path / "a.pdf", build)

    with open_session(source) as session:
        blank = session.insert_blank_page(1)
        assert session.describe(blank).geometry.display_size == (300, 200)
        assert session.describe(blank).origin.kind is PageKind.BLANK
        target = _save(session, tmp_path / "b.pdf")

    assert len(PdfReader(target).pages) == 2


def test_the_pages_of_a_signed_document_are_editable_but_not_its_text(
    tmp_path,
):
    def build(pdf):
        text_page("İmzalı metin")(pdf)
        text_page("İkinci")(pdf)
        signature = pdf.make_indirect(
            Dictionary(
                Type=Name.Sig,
                Filter=Name("/Adobe.PPKLite"),
                ByteRange=Array([0, 1, 2, 3]),
                Contents=b"x",
            )
        )
        pdf.Root.AcroForm = Dictionary(
            SigFlags=3,
            Fields=Array(
                [
                    pdf.make_indirect(
                        Dictionary(FT=Name.Sig, T=b"imza", V=signature)
                    )
                ]
            ),
        )

    source = write_document(tmp_path / "imzali.pdf", build)

    with open_session(source) as session:
        assert session.text_restriction is DocumentRefusalReason.SIGNED

        with pytest.raises(DocumentRefusedError):
            session.replace(find(session, "metin"), "x", policy=_SUBSTITUTE)

        with pytest.raises(DocumentRefusedError):
            session.set_added_texts(0, [_NOTE])

        session.move_pages([1], 0)
        target = _save(session, tmp_path / "yeni.pdf")

    assert _titles(target) == ["İkinci", "İmzalı metin"]


def test_a_source_changed_on_disk_stops_page_edits_and_saving(
    source, tmp_path
):
    with open_session(source) as session:
        session.move_pages([0], 1)
        # Açık dosya Windows'ta yer değiştirtmez ama içine yazılabilir.
        with source.open("ab") as file:
            file.write(b"% eklendi")

        with pytest.raises(DocumentRefusedError) as caught:
            session.save_as(tmp_path / "yeni.pdf")

        assert caught.value.reason is DocumentRefusalReason.CHANGED
        assert not (tmp_path / "yeni.pdf").exists()


def test_saving_after_page_edits_never_overwrites(source, tmp_path):
    target = tmp_path / "var.pdf"
    target.write_bytes(b"benim")

    with open_session(source) as session:
        session.move_pages([0], 1)

        for path in (target, source):
            with pytest.raises(FileExistsError):
                session.save_as(path)

        assert session.has_unsaved_changes

    assert target.read_bytes() == b"benim"


def test_replaced_text_is_absent_from_the_assembled_file(source, tmp_path):
    with open_session(source) as session:
        session.replace(find(session, "Sayfa 1"), "Gizli", policy=_SUBSTITUTE)
        session.replace(find(session, "Gizli"), "Açık", policy=_SUBSTITUTE)
        session.move_pages([0], 9)
        target = _save(session, tmp_path / "yeni.pdf")

    with pikepdf.open(target) as pdf:
        # Ara halin ve kaynağın eski akışları çıktıya taşınmaz.
        contents = [
            item
            for item in pdf.objects
            if isinstance(item, Stream) and b" Tj" in item.read_bytes()
        ]
        assert len(contents) == len(pdf.pages) == 10


def test_page_operations_are_cancellable_and_complete(source, other):
    class Cancelled(Exception):
        pass

    def cancel():
        raise Cancelled

    with open_session(source) as session:
        with pytest.raises(Cancelled):
            session.insert_pages(other, [0], 0, check_cancelled=cancel)

        assert session.page_count == 10
        assert not session.can_undo
        session.insert_pages(other, [0], 0)
        assert session.page_count == 11


def test_discarding_drops_inserted_pages_and_texts(source, other, tmp_path):
    with open_session(source) as session:
        session.set_added_texts(0, [_NOTE])
        session.insert_pages(other, [0], 0)
        session.preview_added_texts(0, [])
        session.discard_changes()
        assert session.order == tuple(range(10))
        assert session.added_texts(0) == ()
        assert not session.can_undo
        session.move_pages([0], 1)
        target = _save(session, tmp_path / "yeni.pdf")

    assert _titles(target)[:2] == ["Sayfa 2", "Sayfa 1"]


@pytest.mark.parametrize(
    "style",
    [{"is_italic": True}, {"is_bold": True, "is_italic": True}],
    ids=["italic", "bold-italic"],
)
@pytest.mark.parametrize("family", list(FontFamily))
def test_italic_text_is_saved_with_page_operations(
    source, tmp_path, family, style
):
    # İtalik yazı tipinin eğim açısı bellekte ondalık, dosyada tam sayıdır.
    target = tmp_path / "sonuç.pdf"

    with open_session(source) as session:
        first, second = session.order[:2]
        session.set_added_texts(first, [replace(_NOTE, family=family, **style)])
        session.move_pages([second], 0)
        session.save_as(target)

    assert _NOTE.text in PdfReader(target).pages[1].extract_text()
