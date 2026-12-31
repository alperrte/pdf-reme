"""Var olan metnin biçiminin değiştirilmesi ve önizleme."""

from dataclasses import replace

import pikepdf
import pytest
from editing_samples import (
    add_page,
    content_bytes,
    core_font,
    find,
    open_session,
    page_text,
    text_page,
    write_document,
)
from pypdf import PdfReader

from pdf_reme.application.editing.new_text import FontFamily, TextFormat
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.domain.document.text import Color, ColorSpace

_RED = Color(ColorSpace.RGB, (0.8, 0.1, 0.1))
_SUBSTITUTE = FontPolicy.ALLOW_SUBSTITUTE


@pytest.fixture
def source(tmp_path):
    return write_document(
        tmp_path / "kaynak.pdf",
        text_page("Bu satır değişmemelidir.", "Toplam tutar yazılı"),
    )


def _style(session, text):
    return session.describe_selection(find(session, text)).style


@pytest.mark.parametrize(
    "change",
    [
        {"family": FontFamily.SERIF},
        {"family": FontFamily.MONO, "size": 9.0},
        {"size": 11.0},
        {"color": _RED},
        {"is_bold": True},
        {"is_italic": True},
        {"is_bold": True, "is_italic": True, "color": _RED},
    ],
    ids=lambda change: "-".join(change),
)
def test_only_the_requested_property_changes(source, tmp_path, change):
    with open_session(source) as session:
        word = find(session, "tutar")
        before = session.describe_selection(word).style
        session.replace(
            word, "tutar", format=TextFormat(**change), policy=_SUBSTITUTE
        )
        after = _style(session, "tutar")
        expected = {
            "family": before.family,
            "size": before.size,
            "color": before.color,
            "is_bold": before.is_bold,
            "is_italic": before.is_italic,
        } | change
        assert {
            name: getattr(after, name) for name in expected
        } == pytest.approx(expected)
        # Komşu kelimeler eski görünüşünde kalır.
        neighbour = _style(session, "Toplam")
        assert neighbour.size == pytest.approx(before.size)
        assert replace(neighbour, size=before.size) == before
        session.save_as(tmp_path / "yeni.pdf")
        session.undo()
        session.save_as(tmp_path / "geri.pdf")

    assert "Toplam tutar yazılı" in PdfReader(
        tmp_path / "yeni.pdf"
    ).pages[0].extract_text()
    assert content_bytes(tmp_path / "geri.pdf") == content_bytes(source)


def test_text_and_format_change_in_one_step(source):
    with open_session(source) as session:
        session.replace(
            find(session, "tutar"),
            "ücret",
            format=TextFormat(size=12, color=_RED, is_bold=True),
            policy=_SUBSTITUTE,
        )
        assert "Toplam ücret yazılı" in page_text(session)
        style = _style(session, "ücret")
        assert style.size == pytest.approx(12)
        assert (style.color, style.is_bold) == (_RED, True)
        session.undo()
        assert not session.can_undo


def test_color_and_size_do_not_need_another_font(source):
    with open_session(source) as session:
        result = session.replace(
            find(session, "tutar"),
            "tutar",
            format=TextFormat(size=12, color=_RED),
        )

    assert result.substitute_fonts == ()


def test_another_font_is_never_used_without_permission(source):
    with (
        open_session(source) as session,
        pytest.raises(EditRefusedError) as caught,
    ):
        session.replace(
            find(session, "tutar"), "tutar", format=TextFormat(is_bold=True)
        )

    assert caught.value.reasons == {EditRefusalReason.FONT_CHANGE_REQUIRED}


def test_an_upright_original_can_be_requested_again(tmp_path):
    def build(pdf):
        add_page(
            pdf,
            b"BT /F1 14 Tf 60 700 Td (Slanted words) Tj ET",
            F1=core_font("Helvetica-BoldOblique"),
        )

    source = write_document(tmp_path / "egik.pdf", build)

    with open_session(source) as session:
        style = _style(session, "words")
        assert (style.is_bold, style.is_italic) == (True, True)
        result = session.replace(
            find(session, "words"),
            "words",
            format=TextFormat(is_italic=False),
            policy=_SUBSTITUTE,
        )
        style = _style(session, "words")

    assert (style.is_bold, style.is_italic) == (True, False)
    # Kullanıcının istediği dik yazı bir kayıp değildir.
    assert not result.lost_italic


def test_too_large_text_is_refused(source):
    with open_session(source) as session:
        with pytest.raises(EditRefusedError) as caught:
            session.replace(
                find(session, "tutar"), "tutar", format=TextFormat(size=400)
            )

        assert caught.value.reasons
        assert not session.can_undo


def test_a_preview_leaves_the_document_and_history_alone(source):
    with open_session(source) as session:
        reference = session.describe(0).reference
        text = page_text(session)
        word = find(session, "tutar")
        preview = session.preview(word, "ücret", policy=_SUBSTITUTE)
        assert "Toplam ücret" in PdfReader(preview.source.path).pages[
            0
        ].extract_text()
        assert session.describe(0).reference == reference
        assert page_text(session) == text
        assert not session.can_undo

        result = session.replace(word, "ücret", policy=_SUBSTITUTE)
        # Görülen sonuç uygulanan sonucun kendisidir.
        assert session.render_source(0) == preview.source
        assert result.page == session.describe(0).reference
        assert result.page.revision == reference.revision + 1


def test_an_abandoned_preview_leaves_nothing_behind(source, tmp_path):
    with open_session(source) as session:
        word = find(session, "tutar")

        for text in ("a", "ab", "abc"):
            session.preview(word, text, policy=_SUBSTITUTE)

        with pytest.raises(EditRefusedError):
            session.preview(word, "😀", policy=_SUBSTITUTE)

        session.rotate_pages([0], 90)
        session.save_as(tmp_path / "yeni.pdf")

    with pikepdf.open(tmp_path / "yeni.pdf") as pdf:
        fonts = pdf.pages[0].Resources.Font
        assert list(fonts.keys()) == ["/F1"]

    assert content_bytes(tmp_path / "yeni.pdf") == content_bytes(source)


def test_a_preview_is_not_reused_after_the_page_changed(source):
    with open_session(source) as session:
        word = find(session, "tutar")
        session.preview(word, "ücret", policy=_SUBSTITUTE)
        session.rotate_pages([0], 90)
        session.replace(find(session, "tutar"), "ücret", policy=_SUBSTITUTE)
        assert session.describe(0).geometry.rotation == 90
        assert "ücret" in page_text(session)


def test_the_letters_that_would_move_are_known_before_editing(source):
    with open_session(source) as session:
        description = session.describe_selection(find(session, "tutar"))

    assert "".join(glyph.text for glyph in description.following) == " yazılı"
