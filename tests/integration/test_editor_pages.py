"""Sayfa işlemlerinden sonra seçim ve kaydırma yeri korunur."""

from editing_samples import text_page, write_document
from editor_app import run_in_app


def _document(path, count):
    return write_document(
        path, *[text_page(f"Sayfa {number}") for number in range(1, count + 1)]
    )


def test_page_operations_keep_the_selection_and_the_place(tmp_path):
    run_in_app(change_pages_far_from_the_top, tmp_path)


def change_pages_far_from_the_top(app):
    app.open(_document(app.folder / "on.pdf", 10))
    workspace = app.workspace
    pages = workspace.strip.pages

    def do(action, count, selected):
        action()
        app.settle()
        assert app.state.page_count == count
        assert pages.selected_rows() == selected, pages.selected_rows()
        # Şerit de büyük görünüm de belgenin başına atlamaz.
        assert pages.verticalScrollBar().value() > 0
        assert app.view.current_position > 1

    app.go_to(6)
    pages.select_rows([6])
    pages.verticalScrollBar().setValue(pages.verticalScrollBar().maximum())
    app.pause()
    place = pages.verticalScrollBar().value()

    do(lambda: workspace.rotate(90), 10, [6])
    assert pages.verticalScrollBar().value() == place

    # Eklenen seçilir; silinince yerine gelen, geri alınca dönen seçilir.
    do(workspace.duplicate, 11, [7])
    do(workspace.add_blank, 12, [8])
    do(workspace.delete_pages, 11, [8])
    do(workspace.undo, 12, [8])
    do(workspace.redo, 11, [8])

    other = _document(app.folder / "ek.pdf", 3)
    do(lambda: workspace.insert_pages(other, [0, 1], 8), 13, [8, 9])
    moved = [app.order[8], app.order[9]]
    do(lambda: workspace.nudge(1), 13, [9, 10])
    assert app.order[9:11] == moved

    # Son sayfanın ardından gelen yoktur; öncekine geçilir.
    pages.select_rows([12])
    app.go_to(12)
    do(workspace.delete_pages, 12, [11])
    do(workspace.undo, 13, [12])
    app.answer_leaving("discard")
