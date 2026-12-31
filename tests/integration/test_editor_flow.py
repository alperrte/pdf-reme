"""Bir kullanıcının belgeyi açıp düzenleyip kaydetmesi, baştan sona."""

from editing_samples import text_page, write_document
from editor_app import CTRL, SHIFT, run_in_app
from pypdf import PdfReader
from PySide6.QtCore import QPointF, Qt


def test_a_document_is_edited_from_opening_to_reopening(tmp_path):
    run_in_app(edit_a_whole_document, tmp_path)


def edit_a_whole_document(app):
    from pdf_reme.presentation.editor.page_view import Tool

    source = write_document(
        app.folder / "rapor.pdf",
        # Yeni metnin harfleri belgede geçerse belgenin yazı tipi korunur.
        text_page(
            "Genel durum", "Bu yazı çok uzun oldu", "Şişli ığdır güçlü kopya"
        ),
        text_page("İkinci sayfa", "Toplam gider"),
        text_page("Son sayfa"),
    )
    other = write_document(
        app.folder / "ek.pdf", text_page("Ek bir"), text_page("Ek iki")
    )
    originals = source.read_bytes(), other.read_bytes()

    app.open(source)
    workspace = app.workspace
    first, second, last = app.order
    assert not app.page.has_unsaved_changes()

    # Başlık ve Türkçe harfler.
    workspace.choose_tool(Tool.EDIT)
    app.replace_word(first, "Genel", "Şığ")
    assert app.text(first).startswith("Şığ durum")
    app.replace_word(first, "uzun", "güçlü")
    assert "Bu yazı çok güçlü oldu" in app.text(first)

    # Bir sözcüğü silmek.
    app.select_word(first, "çok")
    app.key(Qt.Key.Key_Delete)
    app.settle()
    assert "çok" not in app.text(first)
    assert "yazı güçlü" in app.text(first)

    # Boş alana iki satırlık, büyük, renkli, kalın italik metin.
    workspace.choose_tool(Tool.ADD)
    app.click(app.on_page(first, 0.2, 0.45))
    app.type("Ek açıklama: ğüşİıöç")
    app.key(Qt.Key.Key_Return)
    app.type("ikinci satır")
    panel = workspace.text_panel
    panel._size.setValue(20)
    panel.changed.emit("color", "#B42318")
    panel._bold.click()
    panel._italic.click()
    app.pause()
    app.key(Qt.Key.Key_Return, CTRL)
    app.settle()
    (added,) = app.state.added_texts[first]
    assert added.text.size == 20
    assert added.text.is_bold and added.text.is_italic
    assert "ikinci satır" in app.text(first)

    # Sayfa işlemleri.
    workspace.strip.pages.select_rows([1])
    workspace.nudge(-1)
    app.settle()
    assert app.order == [second, first, last]
    workspace.rotate(90)
    app.settle()
    assert app.state.pages[second].geometry.rotation == 90
    workspace.strip.pages.select_rows([1])
    workspace.duplicate()
    app.settle()
    copy = app.order[2]
    assert app.order == [second, first, copy, last]

    # Yalnızca kopya değişir.
    workspace.choose_tool(Tool.EDIT)
    app.go_to(2)
    app.replace_word(copy, "durum", "kopya")
    assert "Şığ kopya" in app.text(copy)
    app.go_to(1)
    assert "Şığ durum" in app.text(first)

    workspace.insert_pages(other, [1], 4)
    app.settle()
    assert app.state.page_count == 5
    assert "Ek iki" in app.text(app.go_to(4))

    # Tek geçmiş: sayfa ve metin işlemleri sırayla geri gelir.
    edited = app.state
    steps = 0

    while app.state.can_undo:
        app.key(Qt.Key.Key_Z, CTRL)
        app.settle()
        steps += 1

    assert steps == 9
    assert app.order == [first, second, last]
    assert app.text(app.go_to(0)).startswith("Genel durum")
    assert not app.page.has_unsaved_changes()

    for step in range(steps):
        if step % 2:
            app.key(Qt.Key.Key_Y, CTRL)
        else:
            app.key(Qt.Key.Key_Z, CTRL | SHIFT)
        app.settle()

    assert app.order == list(edited.order)
    assert not app.state.can_redo
    assert app.page.has_unsaved_changes()

    saved = app.save_in(app.folder, "sonuç")
    assert not app.page.has_unsaved_changes()
    assert (source.read_bytes(), other.read_bytes()) == originals

    # Kaydedilen dosya başka bir okuyucuyla ve uygulamayla açılır.
    reader = PdfReader(saved)
    texts = [page.extract_text() for page in reader.pages]
    assert len(texts) == 5
    assert reader.pages[0].rotation == 90 and "Toplam gider" in texts[0]
    assert "Şığ durum" in texts[1] and "Ek açıklama: ğüşİıöç" in texts[1]
    assert "Şığ kopya" in texts[2] and "ikinci satır" in texts[2]
    assert "Son sayfa" in texts[3] and "Ek iki" in texts[4]

    app.open(saved)
    reopened = app.go_to(1)
    app.workspace.choose_tool(Tool.SELECT)
    row = app.area(reopened, app.find(reopened, "ikinci satır"))
    app.drag(
        QPointF(row.left() + 1, row.center().y()),
        QPointF(row.right() - 1, row.center().y()),
    )
    app.key(Qt.Key.Key_C, CTRL)
    assert app.qt.clipboard().text() == "ikinci satır"
