"""Büyük sayfada seçim geç anlaşılır; o arada yazılan metin kaybolmaz."""

from dataclasses import replace
from threading import Event

import pytest
from editing_samples import text_page, write_document
from editor_app import CTRL, run_in_app
from pypdf import PdfReader
from PySide6.QtCore import Qt


def type_ahead(app, word, text):
    """Motor meşgulken sözcüğü seçip yazar; motoru serbest bırakanı verir.

    Yazılan harfler belgede geçer: yazı tipi değişmeden uygulanabilir."""
    from pdf_reme.presentation.editor.page_view import Tool

    source = write_document(
        app.folder / "belge.pdf", text_page("Genel durum", "Toplam gider")
    )
    app.open(source)
    app.answer_leaving("discard")
    app.workspace.choose_tool(Tool.EDIT)
    gate = Event()
    app.workspace._worker.submit(lambda *_: gate.wait(10), lane="test")
    app.select_word(app.order[0], word)
    app.type(text)

    assert app.workspace.text._draft is None
    assert app.workspace.has_unsaved_changes

    return gate


def save_at_once(app):
    gate = type_ahead(app, "Genel", "Topla")
    popover = app.workspace.popover
    app.key(Qt.Key.Key_S, CTRL)
    gate.set()
    app.wait(popover.isVisible, "kaydetme kutusu")
    app.key(Qt.Key.Key_Escape)
    target = app.save_in(app.folder, "cikti")

    assert "Topla durum" in PdfReader(target).pages[0].extract_text()


def press_enter(app):
    gate = type_ahead(app, "Genel", "Topla")
    app.key(Qt.Key.Key_Return)
    gate.set()
    app.settle()

    assert "Topla durum" in app.text(app.order[0])
    assert not app.workspace.text.is_drafting


def click_another_word(app):
    gate = type_ahead(app, "Genel", "Topla")
    page = app.order[0]
    target = app.area(page, app.find(page, "gider")).center()
    app.click(target)
    app.double_click(target)
    gate.set()
    app.settle()

    assert "Topla durum" in app.text(page)
    assert "Toplam gider" in app.text(page)


def keep_typing_after_enter(app):
    gate = type_ahead(app, "Genel", "Topl")
    app.key(Qt.Key.Key_Return)
    app.type("a")
    gate.set()
    app.settle()

    # Bitirme isteği düştü: taslak açık kalır, harfler durur.
    assert app.workspace.text.is_drafting
    assert app.view.input.toPlainText() == "Topla"
    app.workspace.text.cancel()


def undo_what_was_typed(app):
    gate = type_ahead(app, "Genel", "Topla")
    app.key(Qt.Key.Key_Z, CTRL)
    gate.set()
    app.settle()

    assert app.view.input.toPlainText() == "Genel"
    assert not app.state.can_undo


@pytest.mark.parametrize(
    "scenario",
    [
        save_at_once,
        press_enter,
        click_another_word,
        keep_typing_after_enter,
        undo_what_was_typed,
    ],
)
def test_text_typed_before_the_engine_answers_is_kept(tmp_path, scenario):
    run_in_app(scenario, tmp_path)


def type_over_unsupported_text(app):
    """Değiştirilemeyen metne yazılırsa bekleyen komut da çalışmaz."""
    from pdf_reme.application.editing.refusal import EditRefusalReason
    from pdf_reme.presentation.editor.text_editing import TextEditing

    described = TextEditing._on_described

    def refuse(self, description):
        reasons = frozenset((EditRefusalReason.PARTLY_HIDDEN,))
        described(self, replace(description, reasons=reasons))

    TextEditing._on_described = refuse
    gate = type_ahead(app, "Genel", "Topla")
    app.key(Qt.Key.Key_S, CTRL)
    gate.set()
    app.settle()

    assert not app.workspace.popover.isVisible()
    assert app.workspace.text_panel.isVisible()
    assert app.workspace.text.panel_view.message
    assert "Genel durum" in app.text(app.order[0])


def test_a_refused_text_drops_the_waiting_command(tmp_path):
    run_in_app(type_over_unsupported_text, tmp_path)
