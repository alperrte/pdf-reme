"""Düzenleyicide fare, klavye ve odak davranışları."""

from editing_samples import text_page, write_document
from editor_app import CTRL, run_in_app
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QAbstractButton, QWidget

SCROLL_LIMIT_PAGES = 12


def _open(app, *builders):
    app.open(write_document(app.folder / "belge.pdf", *builders))

    return app.go_to(0)


def test_text_is_edited_with_mouse_and_keyboard(tmp_path):
    run_in_app(edit_text, tmp_path)


def edit_text(app):
    from pdf_reme.presentation.editor.page_view import Tool

    page = _open(app, text_page("Toplam gider tutar", "Alt satir"))
    workspace, view = app.workspace, app.view
    original = app.text(page)

    # Seç aracı: çift tıklama yazmaya başlar, Esc vazgeçer.
    app.double_click(app.area(page, app.find(page, "gider")).center())
    app.wait(lambda: view.draft, "taslak")
    assert workspace.text.selected_text == "gider"
    app.type("s")
    app.key(Qt.Key.Key_Escape)
    app.settle()
    assert view.draft is None
    assert app.text(page) == original and not app.state.can_undo

    # Yazılmakta olan taslak da kaydedilmemiş değişikliktir.
    workspace.choose_tool(Tool.EDIT)
    app.select_word(page, "gider")
    app.type("tutar")
    assert app.page.has_unsaved_changes()

    # Yazarken Ctrl+Z ve Delete belgeye değil metne uygulanır.
    app.key(Qt.Key.Key_Z, CTRL)
    app.key(Qt.Key.Key_Delete)
    assert app.state.page_count == 1 and not app.state.can_redo
    app.key(Qt.Key.Key_Escape)
    app.settle()
    assert app.text(page) == original

    # Metni boşaltmak sözcüğü yanındaki boşlukla birlikte siler.
    app.select_word(page, "gider")
    app.key(Qt.Key.Key_Delete)
    app.settle()
    assert "Toplam tutar" in app.text(page)
    assert app.state.page_count == 1

    # Başka yere tıklamak taslağı uygular.
    app.select_word(page, "tutar")
    app.type("Alt")
    app.click(app.on_page(page, 0.5, 0.9))
    app.settle()
    assert "Toplam Alt" in app.text(page)

    # Sığmayan metin reddedilir; belge değişmez, taslak düzeltilebilir.
    before = app.text(page)
    app.select_word(page, "Toplam")
    app.type("tomTopaltom" * 12)
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert view.draft is not None and view.draft.error is not None
    assert app.text(page) == before
    app.key(Qt.Key.Key_Escape)
    app.settle()

    # Belgenin yazı tipinde olmayan harf: ilk Enter sonucu ve yeni yazı
    # tipini gösterir, ikincisi uygular. Kapatılmış panel nedeni yazmak
    # için yeniden açılır.
    app.select_word(page, "Toplam")
    app.type("Zühre")
    app.settle()
    workspace._close_panel()
    assert not workspace.text_panel.isVisible()
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert workspace.text_panel.isVisible()
    assert view.draft is not None
    assert app.text(page) == before
    assert workspace.text.panel_view.message
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert "Zühre Alt" in app.text(page)
    app.answer_leaving("discard")


def test_added_text_is_placed_moved_and_removed(tmp_path):
    run_in_app(add_text, tmp_path)


def add_text(app):
    from pdf_reme.presentation.editor.page_view import Tool

    page = _open(app, text_page("Baslik", rotation=90), text_page("Iki"))
    workspace, view = app.workspace, app.view

    def added():
        return app.state.added_texts.get(page, ())

    # Boş bırakılan yeni metin iz bırakmaz.
    workspace.choose_tool(Tool.ADD)
    app.click(app.on_page(page, 0.3, 0.5))
    app.key(Qt.Key.Key_Escape)
    app.settle()
    assert not added() and not app.state.can_undo

    # Eski haber yazılacak yerin üstünden çekilir, uyarı kalır.
    for is_warning in (True, False):
        workspace.notice.show_text("Haber", is_warning=is_warning)
        workspace.choose_tool(Tool.ADD)
        app.click(app.on_page(page, 0.3, 0.5))
        assert bool(workspace.notice.text) == is_warning
        app.key(Qt.Key.Key_Escape)
        app.settle()

    workspace.choose_tool(Tool.ADD)
    app.click(app.on_page(page, 0.3, 0.5))
    app.type("Yeni not")
    app.key(Qt.Key.Key_Return, CTRL)
    app.settle()
    (placed,) = added()
    assert "Yeni not" in app.text(page)

    # Döndürülmüş sayfada da ekrandaki yöne doğru taşınır.
    workspace.choose_tool(Tool.SELECT)
    before = app.area(page, app.find(page, "Yeni not"))
    app.click(before.center())
    app.wait(lambda: view.draft, "eklenen metnin seçilmesi")
    app.pause()
    frame = view.draft.frame(view._rect_of(page))
    shown = frame.mapRect(view.draft.lines.box)
    edge = QPointF(shown.center().x(), shown.top() - 3)
    app.drag(edge, edge + QPointF(60, 40))
    app.key(Qt.Key.Key_Return, CTRL)
    app.settle()
    after = app.area(page, app.find(page, "Yeni not"))
    assert abs(after.x() - before.x() - 60) < 3, (before, after)
    assert abs(after.y() - before.y() - 40) < 3, (before, after)
    assert added()[0].text.text == placed.text.text

    app.click(after.center())
    app.wait(lambda: view.draft, "eklenen metnin seçilmesi")
    workspace.text.delete()
    app.settle()
    assert not added()

    for _ in range(3):
        app.key(Qt.Key.Key_Z, CTRL)
        app.settle()

    assert not app.state.can_undo
    app.answer_leaving("discard")


def test_long_document_loads_only_nearby_pages(tmp_path):
    run_in_app(scroll_long_document, tmp_path)


def scroll_long_document(app):
    _open(app, *[text_page(f"Sayfa {number}") for number in range(200)])
    view = app.view

    def requested():
        return len(view._images._images)

    assert view.current_position == 0
    assert requested() < SCROLL_LIMIT_PAGES * 3
    app.go_to(150)
    app.settle()
    assert view.current_position == 150
    assert view.text_of(app.order[150])
    # Aradaki sayfalar ne çizilir ne de çözümlenir.
    assert view.text_of(app.order[75]) is None
    assert requested() < SCROLL_LIMIT_PAGES * 6

    # İmlecin altındaki yer yakınlaşırken yerinde kalır.
    page = app.order[150]
    point = QPointF(view.viewport().rect().center())
    area = view._rect_of(page)
    share = (point.y() - area.y()) / area.height()
    view.set_zoom(view.zoom * 2, point)
    app.pause()
    area = view._rect_of(page)
    assert abs(area.y() + share * area.height() - point.y()) < 3


def test_pages_are_reordered_by_dragging(tmp_path):
    run_in_app(drag_pages, tmp_path)


def drag_pages(app):
    _open(app, *[text_page(f"Sayfa {number}") for number in range(1, 5)])
    pages = app.workspace.strip.pages
    first, second, third, fourth = app.order

    def drop(rows, target, *, after):
        """Seçili sayfaları `target` sırasındaki resmin yarısına bırakır."""
        pages.select_rows(rows)
        cell = pages.visualRect(pages.model().index(target))
        middle = cell.center().y()
        pages.dropEvent(
            QDropEvent(
                QPointF(cell.center().x(), middle + (10 if after else -10)),
                Qt.DropAction.MoveAction,
                pages.model().mimeData([]),
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        app.settle()

    drop([0, 1], 3, after=False)
    assert app.order == [third, first, second, fourth]
    assert pages.selected_rows() == [1, 2]
    drop([3], 0, after=False)
    assert app.order == [fourth, third, first, second]
    drop([0], 3, after=True)
    assert app.order == [third, first, second, fourth]

    # Yerine bırakmak işlem sayılmaz.
    app.key(Qt.Key.Key_Z, CTRL)
    app.settle()
    drop([0], 0, after=True)
    assert app.state.can_redo
    app.answer_leaving("discard")


def test_keyboard_shortcuts(tmp_path):
    run_in_app(use_shortcuts, tmp_path)


def use_shortcuts(app):
    from pdf_reme.presentation.editor.page_view import Tool

    page = _open(app, text_page("Bir iki"), text_page("Uc"), text_page("Dort"))
    workspace, view = app.workspace, app.view
    popover = workspace.popover

    zoom = view.zoom
    app.key(Qt.Key.Key_Plus, CTRL)
    assert view.zoom > zoom
    app.key(Qt.Key.Key_Minus, CTRL)
    assert abs(view.zoom - zoom) < 0.01

    # Sayfa listesinde Delete sayfayı, tuvalde seçili metni siler.
    workspace.strip.pages.select_rows([2])
    workspace.strip.pages.setFocus()
    app.key(Qt.Key.Key_Delete)
    app.settle()
    assert app.state.page_count == 2

    app.go_to(0)
    workspace.choose_tool(Tool.SELECT)
    row = app.area(page, app.find(page, "Bir"))
    app.drag(
        QPointF(row.left() + 1, row.center().y()),
        QPointF(row.right() - 1, row.center().y()),
    )
    app.settle()
    app.key(Qt.Key.Key_Delete)
    app.settle()
    assert app.state.page_count == 2
    assert app.text(page).strip() == "iki"

    # Açık kutuyu Esc yalnızca kapatır.
    app.key(Qt.Key.Key_S, CTRL)
    app.wait(popover.isVisible, "kaydetme kutusu")
    popover.name.setText("deneme")
    popover._folder = app.folder
    popover._other.setChecked(True)
    app.key(Qt.Key.Key_Escape)
    app.wait(lambda: not popover.isVisible(), "kutunun kapanması")
    assert not (app.folder / "deneme.pdf").exists()

    # Aynı ad ikinci kez kullanılamaz; ilk dosya olduğu gibi kalır.
    saved = app.save_in(app.folder, "deneme")
    content = saved.read_bytes()
    app.go_to(1)
    workspace.rotate(90)
    app.settle()
    app.save_in(app.folder, "deneme")
    assert saved.read_bytes() == content
    assert app.page.has_unsaved_changes()
    app.key(Qt.Key.Key_Escape)

    for widget in workspace.findChildren(QWidget):
        if widget.isVisible() and widget.focusPolicy() & (
            Qt.FocusPolicy.TabFocus
        ):
            assert (
                widget.accessibleName()
                or getattr(widget, "text", str)()
                or widget.toolTip()
            ), widget

    app.answer_leaving("discard")


def test_toolbar_fits_the_window_without_clipped_text(tmp_path):
    run_in_app(resize_window, tmp_path)


def resize_window(app):
    from pdf_reme.presentation import app_settings
    from pdf_reme.presentation.i18n import get_language_manager

    _open(app, text_page("Toplam gider tutar"))
    bar = app.workspace.toolbar
    bar.show_document("Cok uzun adli bir yillik faaliyet raporu.pdf")

    for language, size in (("tr", "normal"), ("en", "normal"), ("tr", "xlarge")):
        get_language_manager().set_language(language)
        app_settings.set_text_size(size)
        app.window._apply_text_size()

        for width in (1920, 1440, 1366, 1280, 1100):
            app.window.resize(width, 720)
            app.pause()
            where = f"{language} {size} {app.window.width()}"
            shown = [
                child
                for child in bar.findChildren(QAbstractButton)
                if child.isVisible() and child.text()
            ]
            clipped = [
                child.accessibleName() or child.text()
                for child in shown
                if child.minimumWidth() < child.maximumWidth()
                and child.width() < child.sizeHint().width()
            ]
            assert not clipped, f"{where}: {clipped}"
            assert bar.save.geometry().right() < bar.width(), where

        # Dar pencerede gizlenen araçlar "diğer" menüsündedir.
        assert bar._more.isVisible() != bar._fit_page.isVisible()
