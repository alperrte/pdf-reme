"""Günlük kullanım: bir belgeyi açıp arayarak, düzenleyerek kaydetmek."""

from editing_samples import text_page, write_document
from editor_app import CTRL, run_in_app
from image_samples import file_bytes, picture_page, quarters, render
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication
from pytest import approx

PLACE = (200, 0, 0, 150, 100, 400)


def _search(app, text):
    from pdf_reme.presentation.editor.document_search import SearchStatus

    app.key(Qt.Key.Key_F, CTRL)
    field = app.workspace.search_bar.field
    field.clear()
    field.insert(text)
    field.textEdited.emit(text)
    app.pause(0.3)
    app.wait(
        lambda: app.workspace.search.status is SearchStatus.DONE, "arama"
    )
    app.pause()


def _matches(app):
    search = app.workspace.search

    return [
        (search.position_of(match) + 1, search.snippet(match).match)
        for match in search.matches
    ]


def _at(app, page, x, y):
    """Sayfadaki punto konumunun ekrandaki yeri."""
    from pdf_reme.domain.document.geometry import Point

    return app.view._place_of(app.state.pages[page]).map(Point(x, y))


def _bounds(app, page, index=0):
    app.wait(lambda: app.view.analysis_of(page), "sayfa çözümlemesi")
    outline = app.view.analysis_of(page).images[index].placement.outline
    box = outline.bounds

    return box.left, box.bottom, box.right, box.top


def test_a_document_is_searched_edited_and_saved(tmp_path):
    run_in_app(use_every_tool, tmp_path)


def use_every_tool(app):
    from pdf_reme.presentation.editor import image_editing
    from pdf_reme.presentation.editor.page_view import Tool

    source = write_document(
        app.folder / "rapor.pdf",
        text_page("Yıllık ışık raporu", "Işık ölçümü özeti"),
        text_page("Oda IŞIK değeri", "isik degil", "Topla gider"),
        picture_page(("Im0", quarters(), PLACE)),
        text_page("Son sayfa"),
    )
    original = source.read_bytes()

    # 1-3: aç, Türkçe sözcük ara, üçüncü sonuca git.
    app.open(source)
    workspace, view = app.workspace, app.view
    first, second, picture, last = app.order
    _search(app, "ışık")
    found = [(1, "ışık"), (1, "Işık"), (2, "IŞIK")]
    assert _matches(app) == found
    app.key(Qt.Key.Key_F3)
    app.key(Qt.Key.Key_F3)
    assert workspace.search.active_index == 2
    assert view.current_position == 1

    # 4: bulunan metni kopyala.
    app.key(Qt.Key.Key_Escape)
    assert workspace.text.selected_text == "IŞIK"
    app.key(Qt.Key.Key_C, CTRL)
    assert QApplication.clipboard().text() == "IŞIK"

    # 5: metni değiştir.
    workspace.choose_tool(Tool.EDIT)
    app.replace_word(second, "gider", "değer")
    assert "Topla değer" in app.text(second)

    # 6: yeni metin ekle.
    workspace.choose_tool(Tool.ADD)
    app.click(app.on_page(second, 0.3, 0.6))
    app.type("Yeni ışık notu: ğüşiöç İĞÜŞIÖÇ")
    app.key(Qt.Key.Key_Return, CTRL)
    app.settle()
    assert "ğüşiöç İĞÜŞIÖÇ" in app.text(second)

    # 7-8: görsel ekle, taşı, boyutlandır.
    path = app.folder / "logo.png"
    path.write_bytes(file_bytes(quarters(size=80)))
    image_editing.pick_image = lambda _: path
    app.go_to(2)
    app.wait(lambda: view.analysis_of(picture), "sayfa çözümlemesi")
    workspace.choose_tool(Tool.IMAGE)
    app.settle()
    app.drag(_at(app, picture, 350, 300), _at(app, picture, 450, 200))
    app.settle()
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert _bounds(app, picture, 1) == approx((350, 200, 450, 300), abs=3)
    app.drag(_at(app, picture, 400, 250), _at(app, picture, 380, 290))
    app.settle()
    left, bottom, right, top = _bounds(app, picture, 1)
    assert (left, top) == approx((330, 340), abs=3)
    app.drag(
        _at(app, picture, right, bottom),
        _at(app, picture, right + 50, bottom - 50),
    )
    app.settle()
    placed = _bounds(app, picture, 1)
    assert placed == approx((left, bottom - 50, right + 50, top), abs=3)
    app.key(Qt.Key.Key_Escape)

    # 9-10: sayfayı döndür, sırayı değiştir.
    workspace.strip.pages.select_rows([0])
    workspace.rotate(90)
    app.settle()
    workspace.strip.pages.select_rows([1])
    workspace.nudge(-1)
    app.settle()
    assert app.order == [second, first, picture, last]
    assert app.state.pages[first].geometry.rotation == 90

    # 11: arama, belgenin yeni halini gösterir.
    _search(app, "ışık")
    edited_matches = [(1, "IŞIK"), (1, "ışık"), (2, "ışık"), (2, "Işık")]
    assert _matches(app) == edited_matches
    app.key(Qt.Key.Key_Escape)
    app.key(Qt.Key.Key_Escape)

    # 12: bütün adımlar geri alınır ve yinelenir.
    edited = app.state
    steps = 0

    while app.state.can_undo:
        app.key(Qt.Key.Key_Z, CTRL)
        app.settle()
        steps += 1

    assert steps == 7
    assert app.order == [first, second, picture, last]
    assert not app.page.has_unsaved_changes()
    _search(app, "ışık")
    assert _matches(app) == found
    app.key(Qt.Key.Key_Escape)
    app.key(Qt.Key.Key_Escape)

    while app.state.can_redo:
        app.key(Qt.Key.Key_Y, CTRL)
        app.settle()

    assert app.order == list(edited.order)

    # 13-15: farklı kaydet, yeniden aç; kaynak değişmez.
    saved = app.save_in(app.folder, "sonuç")
    assert not app.page.has_unsaved_changes()
    assert source.read_bytes() == original
    app.open(saved)
    texts = [app.text(app.go_to(position)) for position in range(4)]
    assert "Topla değer" in texts[0] and "İĞÜŞIÖÇ" in texts[0]
    assert texts[1].startswith("Yıllık ışık raporu")
    assert app.state.page_at(1).geometry.rotation == 90
    assert _bounds(app, app.order[2], 1) == approx(placed, abs=0.5)
    _search(app, "ışık")
    assert _matches(app) == edited_matches

    # Dokunulmayan sayfa piksel piksel aynıdır.
    assert (render(source, 3) == render(saved, 3)).all()


def test_closing_or_changing_the_document_during_a_search(tmp_path):
    run_in_app(leave_while_searching, tmp_path)


def leave_while_searching(app):
    from pdf_reme.presentation.editor.document_search import SearchStatus

    lines = [f"satir {number} elma" for number in range(18)]
    long = write_document(
        app.folder / "uzun.pdf", *[text_page(*lines) for _ in range(120)]
    )
    short = write_document(app.folder / "kisa.pdf", text_page("tek elma"))

    def start_search():
        app.key(Qt.Key.Key_F, CTRL)
        search = app.workspace.search
        app.workspace.search_bar.field.setText("elma")
        app.workspace.search_bar._apply()
        app.wait(lambda: search.matches, "ilk sonuç")
        assert search.status is not SearchStatus.DONE

        return search

    # Yeni belge eskisinin sonuçlarını göstermez.
    app.open(long)
    abandoned = start_search()
    app.open(short)
    assert app.state.page_count == 1
    assert app.workspace.search is not abandoned
    assert not app.workspace.search.matches
    _search(app, "elma")
    assert _matches(app) == [(1, "elma")]

    # Arama sürerken kapanan belge ve dosyası hemen bırakılır.
    app.open(long)
    start_search()
    app.workspace.close_requested.emit()
    app.wait(lambda: app.workspace is None, "belgenin kapanması")
    renamed = long.with_name("yeni ad.pdf")
    app.wait(lambda: _renames(long, renamed), "dosyanın bırakılması")

    app.open(renamed)
    start_search()
    app.close()


def _renames(path, target):
    try:
        path.rename(target)
    except PermissionError:
        return False

    return True


def test_an_open_selection_survives_other_documents(tmp_path):
    run_in_app(copy_between_documents, tmp_path)


def copy_between_documents(app):
    """Kopyalanan metin, belge kapandıktan sonra da yapıştırılır."""
    first = write_document(app.folder / "a.pdf", text_page("İlk ığdır şişe"))
    second = write_document(app.folder / "b.pdf", text_page("Başka belge"))
    app.answer_leaving("discard")
    app.open(first)
    page = app.order[0]
    start = app.area(page, app.find(page, "İlk"))
    end = app.area(page, app.find(page, "şişe"))
    app.drag(
        QPointF(start.left() + 1, start.center().y()),
        QPointF(end.right() - 1, end.center().y()),
    )
    app.key(Qt.Key.Key_C, CTRL)
    app.open(second)
    page = app.order[0]
    app.wait(lambda: app.view.analysis_of(page), "sayfa çözümlemesi")
    app.key(Qt.Key.Key_V, CTRL)
    app.key(Qt.Key.Key_Return, CTRL)
    app.settle()
    assert "İlk ığdır şişe" in app.text(page)
    assert "Başka belge" in app.text(page)
