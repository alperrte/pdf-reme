"""Sayfaya eklenen yeni metin: yazım, denetim, geçmiş ve kayıt."""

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
from pikepdf import Array
from pypdf import PdfReader

from pdf_reme.application.editing.new_text import (
    FontFamily,
    NewText,
    TextAlignment,
)
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.geometry import Point
from pdf_reme.domain.document.text import Color, ColorSpace

_BLUE = Color(ColorSpace.RGB, (0.1, 0.2, 0.8))
_NEW = NewText(
    "Şımarık Öğrenci İçin Not",
    Point(80, 400),
    FontFamily.SANS,
    16,
    _BLUE,
)
_EXISTING = "Bu satır değişmemelidir."


@pytest.fixture
def source(tmp_path):
    return write_document(
        tmp_path / "kaynak.pdf", text_page(_EXISTING, "İkinci satır")
    )




def _reasons(call):
    with pytest.raises(EditRefusedError) as caught:
        call()

    return caught.value.reasons


def test_new_text_is_real_searchable_text(source, tmp_path):
    before = source.read_bytes()
    target = tmp_path / "yeni.pdf"

    with open_session(source) as session:
        session.set_added_texts(0, [_NEW])
        (placed,) = session.added_texts(0)
        (found,) = session.page(0).layout.find("Öğrenci")
        session.save_as(target)

    assert placed.text == _NEW
    assert placed.fonts == ("LiberationSans-Regular",)
    assert found.glyphs[0].style.fill_color == _BLUE
    text = PdfReader(target).pages[0].extract_text()
    assert _EXISTING in text
    assert _NEW.text in text
    assert source.read_bytes() == before

    with pikepdf.open(target) as pdf:
        assert "/Annots" not in pdf.pages[0].obj

    with open_session(target) as reopened:
        assert _NEW.text in page_text(reopened)
        # Kaydedilen metin artık belgenin kendi metnidir.
        assert reopened.added_texts(0) == ()
        word = find(reopened, "Öğrenci")
        reopened.replace(word, "Öğretmen")
        assert "Şımarık Öğretmen" in page_text(reopened)


@pytest.mark.parametrize("family", FontFamily)
@pytest.mark.parametrize("is_bold", [False, True])
@pytest.mark.parametrize("is_italic", [False, True])
def test_every_style_is_written_with_its_own_font(
    source, family, is_bold, is_italic
):
    new = replace(_NEW, family=family, is_bold=is_bold, is_italic=is_italic)

    with open_session(source) as session:
        session.set_added_texts(0, [new])
        (placed,) = session.added_texts(0)
        style = session.describe_selection(find(session, "Not")).style

    (font,) = placed.fonts
    assert not placed.lost_italic
    assert ("Bold" in font) is style.is_bold is is_bold
    assert ("Italic" in font) is style.is_italic is is_italic
    assert style.family is family
    assert style.size == pytest.approx(_NEW.size)
    assert style.color == _BLUE


def test_a_character_without_an_italic_face_is_reported(source):
    with open_session(source) as session:
        placed = session.measure_text(replace(_NEW, text="5 ₺", is_italic=True))

    assert placed.lost_italic


@pytest.mark.parametrize("alignment", TextAlignment)
def test_lines_are_aligned_to_the_given_point(source, alignment):
    new = replace(_NEW, text="Kısa\nDaha uzun satır", alignment=alignment)
    new = replace(new, position=Point(300, 400))

    with open_session(source) as session:
        session.set_added_texts(0, [new])
        lines = [
            find(session, text)
            for text in new.text.split("\n")
        ]
        boxes = [
            session.page(0).layout.selection_box(line)[0] for line in lines
        ]

    anchors = {
        TextAlignment.LEFT: lambda box: box.left,
        TextAlignment.CENTER: lambda box: (box.left + box.right) / 2,
        TextAlignment.RIGHT: lambda box: box.right,
    }
    assert [anchors[alignment](box) for box in boxes] == pytest.approx(
        [300, 300], abs=0.1
    )
    assert boxes[1].top < boxes[0].bottom + 4


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_text_is_upright_where_it_was_placed_on_a_turned_page(
    tmp_path, rotation
):
    source = write_document(
        tmp_path / "donuk.pdf", text_page(_EXISTING, rotation=rotation)
    )
    new = replace(_NEW, position=Point(300, 420), rotation=rotation)

    with open_session(source) as session:
        session.set_added_texts(0, [new])
        page = session.page(0)
        (line,) = [
            line for line in page.layout.lines if line.text == new.text
        ]
        box = page.layout.selection_box(find(session, new.text))[0]
        corner = page.content.geometry.to_display.apply(new.position)

    # Ekranda soldan sağa yazılır ve verilen köşeden başlar.
    assert line.text == new.text
    assert box.right - box.left > box.top - box.bottom
    assert (box.left, box.top) == pytest.approx(
        (corner.x, corner.y), abs=new.size * 0.4
    )


def test_a_cropped_page_with_an_offset_and_user_unit(tmp_path):
    def build(pdf):
        page = add_page(
            pdf, b"BT /F1 12 Tf 1 0 0 1 150 500 Tm (Existing) Tj ET",
            F1=core_font(),
        )
        page.MediaBox = Array([-50, -50, 545, 792])
        page.CropBox = Array([100, 100, 500, 700])
        page.UserUnit = 2

    source = write_document(tmp_path / "kirpik.pdf", build)

    with open_session(source) as session:
        session.set_added_texts(0, [replace(_NEW, position=Point(120, 400))])
        assert _NEW.text in page_text(session)

        # Görünen alanın dışında kalan metin kaybolurdu.
        assert _reasons(
            lambda: session.set_added_texts(
                0, [replace(_NEW, position=Point(20, 400))]
            )
        ) == {EditRefusalReason.OUTSIDE_VISIBLE_AREA}
        assert session.added_texts(0)[0].text.position == Point(120, 400)


@pytest.mark.parametrize(
    ("position", "is_whole"),
    [
        # Üstte ve altta harflerin bir bölümü, yanlarda tek harf dışarıda.
        (Point(80, 700), True),
        (Point(80, 712), False),
        (Point(80, 745), False),
        (Point(80, 130), True),
        (Point(80, 88), False),
        (Point(80, 75), False),
        (Point(30, 400), False),
        (Point(460, 400), False),
    ],
)
def test_text_partly_off_the_visible_page_is_refused(
    tmp_path, position, is_whole
):
    def build(pdf):
        page = add_page(
            pdf, b"BT /F1 12 Tf 1 0 0 1 150 500 Tm (Existing) Tj ET",
            F1=core_font(),
        )
        page.CropBox = Array([40, 60, 500, 700])

    source = write_document(tmp_path / "kirpik.pdf", build)
    new = replace(_NEW, text="ÜÖŞ", size=40, position=position)

    with open_session(source) as session:
        if is_whole:
            session.set_added_texts(0, [new])
            assert new.text in page_text(session)
        else:
            assert _reasons(lambda: session.set_added_texts(0, [new])) == {
                EditRefusalReason.OUTSIDE_VISIBLE_AREA
            }
            assert session.added_texts(0) == ()


@pytest.mark.parametrize("page_rotation", [0, 90])
@pytest.mark.parametrize(
    ("text", "alignment", "edge", "inward"),
    [("Teklif f", TextAlignment.RIGHT, 500, -12), ("jale", TextAlignment.LEFT, 40, 12)],
)
def test_slanted_ink_beyond_the_page_edge_is_refused(
    tmp_path, text, alignment, edge, inward, page_rotation
):
    def build(pdf):
        page = add_page(
            pdf, b"BT /F1 12 Tf 1 0 0 1 150 600 Tm (Existing) Tj ET",
            F1=core_font(),
        )
        page.CropBox = Array([40, 60, 500, 700])
        page.Rotate = page_rotation

    source = write_document(tmp_path / "egik.pdf", build)
    # Harfin kutusu sayfaya tam sığar, eğik ucu yanından taşar.
    flush = NewText(
        text, Point(edge, 400), FontFamily.SERIF, 72, _BLUE,
        is_italic=True, alignment=alignment,
    )

    with open_session(source) as session:
        assert _reasons(lambda: session.set_added_texts(0, [flush])) == {
            EditRefusalReason.OUTSIDE_VISIBLE_AREA
        }
        upright = replace(flush, is_italic=False, text="Hale")
        session.set_added_texts(0, [upright])
        inside = replace(flush, position=Point(edge + inward, 400))
        session.set_added_texts(0, [inside])
        assert text in page_text(session)


def test_added_text_is_edited_moved_and_deleted_as_separate_steps(source):
    second = replace(_NEW, text="Alt not", position=Point(80, 200))
    moved = replace(_NEW, text="Taşınan metin", position=Point(200, 300))

    with open_session(source) as session:
        original = page_text(session)
        session.set_added_texts(0, [_NEW])
        session.set_added_texts(0, [_NEW, second])
        session.set_added_texts(0, [moved, second])
        session.set_added_texts(0, [second])
        states = []

        while session.undo():
            states.append([item.text for item in session.added_texts(0)])

        assert states == [[moved, second], [_NEW, second], [_NEW], []]
        assert page_text(session) == original
        assert not session.has_unsaved_changes

        while session.redo():
            pass

        assert [item.text for item in session.added_texts(0)] == [second]
        assert "Taşınan" not in page_text(session)
        assert "Alt not" in page_text(session)


def test_deleting_the_last_text_restores_the_original_streams(
    source, tmp_path
):
    with open_session(source) as session:
        session.set_added_texts(0, [_NEW])
        session.set_added_texts(0, [])
        session.save_as(tmp_path / "geri.pdf")

    assert content_bytes(tmp_path / "geri.pdf") == content_bytes(source)


def test_unchanged_texts_are_not_a_step(source):
    with open_session(source) as session:
        session.set_added_texts(0, [])
        assert not session.can_undo
        session.set_added_texts(0, [_NEW])
        session.set_added_texts(0, [_NEW])
        session.undo()
        assert not session.can_undo


def test_existing_text_is_still_editable_next_to_added_text(source, tmp_path):
    with open_session(source) as session:
        session.set_added_texts(0, [_NEW])
        session.replace(find(session, "İkinci"), "Bin")
        # Var olan metin değişince eklenen metin hâlâ ayrı bilinir.
        assert [item.text for item in session.added_texts(0)] == [_NEW]
        moved = replace(_NEW, position=Point(100, 300))
        session.set_added_texts(0, [moved])
        assert "Bin satır" in page_text(session)
        session.set_added_texts(0, [])
        assert _NEW.text not in page_text(session)
        assert "Bin satır" in page_text(session)
        session.save_as(tmp_path / "yeni.pdf")

    text = PdfReader(tmp_path / "yeni.pdf").pages[0].extract_text()
    assert "Bin satır" in text
    assert _NEW.text not in text


def test_added_text_is_not_edited_as_document_text(source):
    with open_session(source) as session:
        session.set_added_texts(0, [_NEW])
        word = find(session, "Öğrenci")
        assert _reasons(lambda: session.replace(word, "Kişi")) == {
            EditRefusalReason.ADDED_TEXT_SELECTED
        }


def test_unbalanced_page_content_does_not_reach_the_new_text(tmp_path):
    """Sayfa kendi `q` ve `BT` işleçlerini kapatmamış, ölçeği değiştirmiş."""

    def build(pdf):
        add_page(
            pdf,
            b"q 0.5 0 0 0.5 0 0 cm 1 0 0 rg "
            b"BT /F1 24 Tf 1 0 0 1 120 1400 Tm (Existing) Tj",
            F1=core_font(),
        )

    source = write_document(tmp_path / "acik.pdf", build)

    with open_session(source) as session:
        session.set_added_texts(0, [_NEW])
        glyph = find(session, "Not").glyphs[0]
        box = session.page(0).layout.selection_box(find(session, _NEW.text))[0]

    assert glyph.style.fill_color == _BLUE
    assert box.left == pytest.approx(80, abs=2)


def test_new_text_over_existing_text_is_the_users_choice(source):
    with open_session(source) as session:
        existing = find(session, "satır")
        box = session.page(0).layout.selection_box(existing)[0]
        session.set_added_texts(
            0, [replace(_NEW, position=Point(box.left, box.top))]
        )
        assert session.added_texts(0)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("sekme\tvar", EditRefusalReason.CONTROL_CHARACTER),
        ("emoji 😀", EditRefusalReason.UNSUPPORTED_CHARACTER),
    ],
)
def test_text_that_cannot_be_written_is_refused(source, text, reason):
    with open_session(source) as session:
        assert _reasons(
            lambda: session.set_added_texts(0, [replace(_NEW, text=text)])
        ) == {reason}
        assert not session.can_undo


def test_a_preview_is_applied_without_being_prepared_again(source):
    with open_session(source) as session:
        preview = session.preview_added_texts(0, [_NEW])
        assert session.added_texts(0) == ()
        assert not session.can_undo
        assert _NEW.text in PdfReader(preview.source.path).pages[
            preview.source.index
        ].extract_text()
        assert _NEW.text not in page_text(session)
        session.set_added_texts(0, [_NEW])
        assert session.render_source(0) == preview.source


def test_a_copy_of_the_page_carries_its_own_added_text(source, tmp_path):
    with open_session(source) as session:
        session.set_added_texts(0, [_NEW])
        (copy,) = session.duplicate_pages([0])
        session.rotate_pages([copy], 90)
        session.set_added_texts(copy, [])
        assert _NEW.text not in page_text(session, copy)
        assert _NEW.text in page_text(session, 0)
        session.save_as(tmp_path / "yeni.pdf")

    first, second = PdfReader(tmp_path / "yeni.pdf").pages
    assert _NEW.text in first.extract_text()
    assert _NEW.text not in second.extract_text()
    assert _EXISTING in second.extract_text()


def test_text_is_added_to_a_blank_page(source, tmp_path):
    with open_session(source) as session:
        blank = session.insert_blank_page(1)
        session.set_added_texts(blank, [_NEW])
        session.save_as(tmp_path / "yeni.pdf")

    assert _NEW.text in PdfReader(tmp_path / "yeni.pdf").pages[1].extract_text()


def test_text_is_added_next_to_a_form(tmp_path):
    def build(pdf):
        form = make_form(pdf, b"BT /F1 14 Tf 60 700 Td (In a form) Tj ET")
        add_page(pdf, b"/X0 Do", xobjects={"X0": form}, F1=core_font())

    source = write_document(tmp_path / "form.pdf", build)

    with open_session(source) as session:
        session.set_added_texts(0, [_NEW])
        assert "In a form" in page_text(session)
        assert _NEW.text in page_text(session)
