"""Düzenleyicide belge içinde arama ve klavye kısayolları."""

import pikepdf
import pytest
from editing_samples import add_page, text_page, write_document
from editor_app import CTRL, SHIFT, run_in_app
from pikepdf import Array, Dictionary, Name, String
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

from pdf_reme.presentation.editor.shortcuts import (
    GROUPS,
    Command,
    keys_of,
)


def _open(app, *builders, name="belge.pdf"):
    app.open(write_document(app.folder / name, *builders))

    return app.go_to(0)


def _search(app, text):
    """Ctrl+F ile açar, yazar ve aramanın bitmesini bekler."""
    app.key(Qt.Key.Key_F, CTRL)
    field = app.workspace.search_bar.field
    assert field.hasFocus()
    field.clear()
    field.insert(text)
    field.textEdited.emit(text)
    app.pause(0.3)
    _wait_for_results(app)


def _wait_for_results(app):
    from pdf_reme.presentation.editor.document_search import SearchStatus

    app.wait(
        lambda: app.workspace.search.status is SearchStatus.DONE, "arama"
    )
    app.pause()


def _found(app):
    """Geçişlerin sayfa sırası ve metni."""
    search = app.workspace.search

    return [
        (search.position_of(match), search.snippet(match).match)
        for match in search.matches
    ]


def _active(app):
    return app.workspace.search.active_index


def test_matches_are_found_and_visited_in_order(tmp_path):
    run_in_app(visit_matches, tmp_path)


def visit_matches(app):
    _open(
        app,
        text_page("İstanbul hava durumu", "Ankara ve İSTANBUL"),
        text_page("Sayfada yok"),
        text_page("Son istanbul ISTANBUL"),
    )
    workspace, view = app.workspace, app.view
    pages = app.order
    bar = workspace.search_bar
    _search(app, "istanbul")

    assert _found(app) == [
        (0, "İstanbul"),
        (0, "İSTANBUL"),
        (2, "istanbul"),
        (2, "ISTANBUL"),
    ]
    assert _active(app) == 0 and bar._count.text() == "1 / 4"
    # Hepsi işaretlidir, etkin olan ayrıdır; belgeye bir şey yazılmaz.
    assert len(view._marks[pages[0]].spans) == 2
    assert not app.state.can_undo and not app.state.has_unsaved_changes

    # Enter, F3 ve geri yönleri; sonuçta olunan sayfaya gidilir.
    app.key(Qt.Key.Key_Return)
    assert _active(app) == 1
    app.key(Qt.Key.Key_F3)
    assert _active(app) == 2 and view.current_position == 2
    app.key(Qt.Key.Key_F3, SHIFT)
    assert _active(app) == 1 and view.current_position == 0
    app.key(Qt.Key.Key_Return, SHIFT)
    app.key(Qt.Key.Key_Return, SHIFT)
    assert _active(app) == 3, "baştan sona sarmalı"
    assert view.current_position == 2

    # Yazılıp hemen silinen harf, Enter'ın sonraki sonuca gitmesini önlemez.
    field = bar.field
    field.textEdited.emit(field.text() + "x")
    assert bar._typing.isActive()
    QTest.keyClick(field, Qt.Key.Key_Return)
    assert _active(app) == 0
    app.key(Qt.Key.Key_Return, SHIFT)
    assert _active(app) == 3

    # Arama kutusundaki Ctrl+A yalnızca yazılanı seçer.
    app.key(Qt.Key.Key_A, CTRL)
    assert bar.field.selectedText() == "istanbul"
    assert not workspace.text.has_selection

    # Büyük küçük harf ve tam sözcük.
    bar._case.click()
    _wait_for_results(app)
    assert _found(app) == [(2, "istanbul")]
    bar._case.click()
    bar.field.setText("istan")
    bar._whole.click()
    _wait_for_results(app)
    assert _found(app) == [] and bar._count.text() == "Sonuç yok"
    bar._whole.click()
    _wait_for_results(app)
    assert len(_found(app)) == 4

    # Listeden seçilen sonuca gidilir.
    bar.list_button.click()
    app.pause()
    results = workspace.results
    assert results.isVisible()
    row = results.list.model().index(0)
    results.list.clicked.emit(row)
    app.pause()
    assert _active(app) == 0 and view.current_position == 0
    assert "Sayfa 1" in row.data()

    # Esc kapatır ve bulunan geçişi seçili bırakır.
    bar.field.setFocus()
    app.key(Qt.Key.Key_Escape)
    assert not bar.isVisible() and not results.isVisible()
    assert workspace.text.selected_text == "İstan"
    assert view.hasFocus()

    # Seçili metinle açılan arama onu arar; "İ", "I" harfini bulmaz.
    app.key(Qt.Key.Key_F, CTRL)
    _wait_for_results(app)
    assert bar.field.text() == "İstan" and len(_found(app)) == 3


def test_an_unread_result_does_not_pull_the_reader_back(tmp_path):
    run_in_app(leave_an_unread_result, tmp_path)


def leave_an_unread_result(app):
    """Sonucun sayfası okunmadan başka yere gidilirse orada kalınır."""
    lines = [f"satir {number} elma armut" for number in range(60)]
    _open(
        app,
        *[text_page(*lines) for _ in range(30)],
        text_page("Aranan hedef"),
    )
    workspace, view = app.workspace, app.view
    _search(app, "hedef")
    assert view.current_position == 30

    def leave_by(move):
        # Sayfa bırakılır ki geçiş yeniden okunmayı beklesin.
        app.go_to(0)
        workspace._texts.restart()
        app.wait(lambda: view.text_of(app.order[0]), "ilk sayfa")
        workspace._texts._values.pop(app.order[30], None)
        workspace.search.step(1)
        assert view._sought is not None
        move()
        place = view.current_position
        app.wait(lambda: view.text_of(app.order[place]), "gidilen sayfa")
        app.settle()

        return place, view.current_position

    bar = view.verticalScrollBar()
    assert leave_by(lambda: workspace._show_position(5)) == (5, 5)
    assert leave_by(lambda: app.view.setFocus() or app.key(Qt.Key.Key_Home)) == (
        0,
        0,
    )
    before, after = leave_by(
        lambda: bar.triggerAction(bar.SliderAction.SliderPageStepSub)
    )
    assert before == after < 30
    # Yerinde kalınırsa sonuç okununca gösterilir.
    assert leave_by(lambda: None) == (30, 30)


def test_results_follow_every_change(tmp_path):
    run_in_app(change_document, tmp_path)


def change_document(app):
    from pdf_reme.presentation.editor.page_view import Tool

    _open(
        app,
        text_page("gider tutar", "toplam gider"),
        text_page("ikinci gider"),
        text_page("bos"),
    )
    workspace = app.workspace
    first, second, _ = app.order
    _search(app, "gider")
    assert _found(app) == [(0, "gider"), (0, "gider"), (1, "gider")]

    def after(change):
        change()
        app.settle()
        _wait_for_results(app)

        # Her geçiş, belgenin bu anki halindeki harfleri gösterir.
        for match in workspace.search.matches:
            layout = app.view.text_of(match.page_id)
            assert (
                layout is None
                or layout.match_selection(*match.span).text == "gider"
            )

        return [position for position, _ in _found(app)]

    # Metin değişince.
    workspace.choose_tool(Tool.EDIT)
    app.select_word(first, "gider")
    app.type("tutar")
    assert after(lambda: app.key(Qt.Key.Key_Return)) == [0, 1]
    assert after(workspace.undo) == [0, 0, 1]
    assert after(workspace.redo) == [0, 1]
    assert after(workspace.undo) == [0, 0, 1]

    # Sayfa taşıma, ekleme, çoğaltma ve silme.
    workspace._select_pages([second])
    assert after(lambda: workspace.move_to(0)) == [0, 1, 1]
    workspace._select_pages([second])
    assert after(workspace.add_blank) == [0, 2, 2]
    workspace._select_pages([second])
    assert after(workspace.duplicate) == [0, 1, 3, 3]
    workspace._select_pages([second])
    assert after(workspace.delete_pages) == [0, 2, 2]
    assert after(workspace.undo) == [0, 1, 3, 3]

    # Liste belgeye yetişmeden basılan satırda yazan sonuç açılır.
    def choose_last(change):
        workspace.search._announcing.setInterval(60_000)
        shown = results._model.matches[-1]
        change()
        app.settle()
        assert results._model.matches is not workspace.search.matches
        results._choose(results._model.index(len(results._model.matches) - 1))
        workspace.search._announcing.setInterval(0)
        after(app.view.setFocus)

        return shown

    workspace._list_results(True)
    results = workspace.results
    workspace._select_pages([app.state.order[0]])
    shown = choose_last(workspace.delete_pages)
    assert workspace.search.active == shown
    shown = choose_last(workspace.undo)
    assert workspace.search.active == shown
    workspace._select_pages([shown.page_id])
    assert choose_last(workspace.delete_pages).page_id not in app.state.pages
    assert workspace.search.active.page_id in app.state.pages
    after(workspace.undo)

    # Silinen sayfadaki geçiş etkin kalmaz.
    workspace.search.choose(workspace.search.matches[0])
    workspace._select_pages([second])
    after(workspace.delete_pages)
    assert workspace.search.active.page_id in app.state.pages
    app.answer_leaving("discard")


def test_page_management_hides_the_search(tmp_path):
    run_in_app(manage_while_searching, tmp_path)


def manage_while_searching(app):
    from pdf_reme.presentation.editor.page_view import Tool

    _open(app, text_page("gider"), text_page("tutar gider"))
    workspace, bar = app.workspace, app.workspace.search_bar
    _search(app, "gider")
    workspace.manage_pages(True)
    app.pause()
    assert not bar.isVisible() and workspace.search.is_open

    # Sayfa yönetiminde aramak belgeye döner.
    app.key(Qt.Key.Key_F3)
    assert bar.isVisible() and bar.field.hasFocus()
    assert not workspace._is_managing and bar.field.text() == "gider"

    # Yazılmakta olan metin aramaya geçince kaybolmaz; dönünce sürer.
    page = app.go_to(0)
    workspace.choose_tool(Tool.EDIT)
    app.select_word(page, "gider")
    app.type("geli")
    app.key(Qt.Key.Key_F, CTRL)
    app.key(Qt.Key.Key_F3)
    app.key(Qt.Key.Key_Escape)
    assert app.view.draft.text == "geli" and app.view.input.hasFocus()
    app.type("r")

    # Yazı tipi değişeceği için ilk Enter sonucu gösterir, ikincisi uygular.
    for _ in range(2):
        app.key(Qt.Key.Key_Return)
        app.settle()

    assert app.text(page) == "gelir"
    app.key(Qt.Key.Key_F, CTRL)
    _wait_for_results(app)

    # Arama, başka belge açılınca taşınmaz.
    app.answer_leaving("discard")
    _open(app, text_page("gider"), name="baska.pdf")
    assert not app.workspace.search.is_open
    assert not app.workspace.search.matches


def test_reason_is_told_when_nothing_can_be_found(tmp_path):
    run_in_app(search_unsearchable, tmp_path)


def _scan(pdf):
    page = add_page(pdf, b"q 400 0 0 400 60 200 cm /Im0 Do Q")
    page.Resources.XObject = Dictionary(
        Im0=pdf.make_stream(
            b"\x80" * 100,
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=10,
            Height=10,
            ColorSpace=Name.DeviceGray,
            BitsPerComponent=8,
        )
    )


def search_unsearchable(app):
    _open(app, _scan)
    _search(app, "gider")
    bar = app.workspace.search_bar
    assert _found(app) == []
    assert bar._note.isVisible() and "taran" in bar._note.text().lower()
    assert bar.field.accessibleDescription() == "Sonuç yok"

    # İmzalı belge değiştirilemez ama aranır ve metni seçilir.
    signed = app.folder / "imzali.pdf"
    write_document(signed, text_page("imza gider"))

    with pikepdf.open(signed, allow_overwriting_input=True) as pdf:
        field = pdf.make_indirect(
            Dictionary(
                FT=Name.Sig,
                T=String("Imza"),
                V=Dictionary(
                    Type=Name.Sig,
                    ByteRange=Array([0, 10, 20, 10]),
                    Contents=String("x"),
                ),
            )
        )
        pdf.Root.AcroForm = Dictionary(Fields=Array([field]), SigFlags=3)
        pdf.save(signed)

    app.open(signed)
    page = app.order[0]
    assert app.state.text_restriction is not None
    _search(app, "gider")
    assert _found(app) == [(0, "gider")]
    app.key(Qt.Key.Key_Escape)
    assert app.workspace.text.selected_text == "gider"
    assert "imza" in app.text(page)


def test_pages_are_turned_and_help_lists_every_key(tmp_path):
    run_in_app(use_keys, tmp_path)


def use_keys(app):
    from pdf_reme.presentation.editor.shortcuts_window import ShortcutsWindow

    _open(app, *[text_page(f"sayfa {number}") for number in range(4)])
    view = app.view
    app.key(Qt.Key.Key_PageDown, CTRL)
    app.key(Qt.Key.Key_PageDown, CTRL)
    assert view.current_position == 2
    app.key(Qt.Key.Key_PageUp, CTRL)
    assert view.current_position == 1
    assert app.workspace.strip.pages.selected_rows() == [1]
    app.key(Qt.Key.Key_End)
    assert view.current_position == 3
    app.key(Qt.Key.Key_PageDown, CTRL)
    assert view.current_position == 3

    window = ShortcutsWindow(app.workspace)
    texts = [label.text() for label in window.findChildren(QLabel)]
    window.deleteLater()

    for commands in GROUPS.values():
        for command in commands:
            assert any(keys_of(command)[0] in text for text in texts)

    assert not [text for text in texts if "edit.keys" in text]


def test_every_command_is_in_the_help_once():
    listed = [command for group in GROUPS.values() for command in group]

    assert sorted(command.name for command in listed) == sorted(
        command.name for command in Command
    )


@pytest.mark.parametrize("command", list(Command))
def test_ctrl_and_function_keys_belong_to_one_command(command):
    others = {
        keys
        for other in Command
        if other is not command
        for keys in keys_of(other)
    }

    # Odaktaki nesneye göre anlamı değişenler değiştiricisiz tuşlardır.
    assert not {
        keys
        for keys in keys_of(command)
        if keys.startswith(("Ctrl", "F"))
    } & others
