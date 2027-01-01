"""Sayfa işlemlerinden sonra seçim ve kaydırma yeri korunur."""

import sys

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


def test_pages_are_moved_to_a_chosen_place(tmp_path):
    run_in_app(move_pages_to_a_place, tmp_path)


def move_pages_to_a_place(app):
    app.open(_document(app.folder / "on.pdf", 10))
    workspace = app.workspace
    workspace.manage_pages(True)
    app.settle()
    grid, panel = workspace.grid, workspace.page_panel
    original = list(app.order)

    def pick(*rows):
        grid.pages.select_rows(rows)
        app.pause()

    pick(2, 5)
    workspace._actions.move_to(0)
    app.settle()
    assert app.order[:2] == [original[2], original[5]]
    assert grid.pages.selected_rows() == [0, 1]

    workspace.undo()
    app.settle()
    assert list(app.order) == original

    # Sıra numarası, seçilen ilk sayfanın yeni yeridir.
    pick(0)
    panel._position.setText("7")
    panel._position.returnPressed.emit()
    app.settle()
    assert app.order.index(original[0]) == 6
    assert grid.pages.selected_rows() == [6]

    # Belgede olmayan sıra kabul edilmez.
    for wrong in ("0", "11", ""):
        panel._position.setText(wrong)
        panel._move()
        app.settle()
        assert app.order.index(original[0]) == 6

    pick(0)
    workspace._actions.move_to(sys.maxsize)
    app.settle()
    assert app.order[-1] == original[1]
    app.answer_leaving("discard")


def test_thumbnails_are_enlarged_without_losing_the_place(tmp_path):
    run_in_app(change_thumbnail_size, tmp_path)


def change_thumbnail_size(app):
    app.open(_document(app.folder / "on.pdf", 40))
    app.workspace.manage_pages(True)
    app.settle()
    grid = app.workspace.grid
    pages = grid.pages
    pages.select_rows([20])
    pages.verticalScrollBar().setValue(pages.verticalScrollBar().maximum())
    app.pause()
    first = pages._visible_rows()[0]
    width = pages.thumbnail.width()

    grid.step_size(1)
    app.pause()
    assert pages.thumbnail.width() > width
    assert first in pages._visible_rows()
    assert pages.selected_rows() == [20]

    for _ in range(10):
        grid.step_size(-1)

    assert pages.thumbnail.width() < width
    assert not grid._smaller.isEnabled()

    for _ in range(10):
        grid.step_size(1)

    assert not grid._larger.isEnabled()
