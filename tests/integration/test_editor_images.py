"""Düzenleyicide görsel seçme, taşıma, ekleme ve geri alma davranışları."""

import pikepdf
from editing_samples import text_page, write_document
from editor_app import CTRL, SHIFT, run_in_app
from image_samples import file_bytes, picture_page, quarters
from PIL import Image
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDropEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from pytest import approx

# Sayfa 595×842; görsel yazılardan ve kenarlardan uzakta.
PLACE = (200, 0, 0, 150, 100, 400)
BOUNDS = (100, 400, 300, 550)


def _open(app, *builders):
    app.answer_leaving("discard")
    app.open(write_document(app.folder / "belge.pdf", *builders))
    page = app.go_to(0)
    _images(app, page)

    return page


def _images(app, page):
    app.wait(lambda: app.view.analysis_of(page), "sayfa çözümlemesi")

    return app.view.analysis_of(page).images


def _bounds(app, page, index=0):
    box = _images(app, page)[index].placement.outline.bounds

    return box.left, box.bottom, box.right, box.top


def _at(app, page, x, y):
    """Sayfada görünen, y'si yukarı bakan punto konumunun ekrandaki yeri."""
    from pdf_reme.domain.document.geometry import Point

    return _place(app, page).map(Point(x, y))


def _place(app, page):
    return app.view._place_of(app.state.pages[page])


def _select(app, page, x=150, y=450):
    app.click(_at(app, page, x, y))
    app.settle()
    assert app.workspace.images.has_selection


def _commands(app):
    """Geçmişteki işlem sayısı; belgeyi değiştirmeden bırakır."""
    count = 0

    while app.state.can_undo:
        app.workspace.undo()
        app.settle()
        count += 1

    for _ in range(count):
        app.workspace.redo()
        app.settle()

    return count


def _image_file(app, name="yeni.png", image=None):
    path = app.folder / name
    path.write_bytes(file_bytes(image or quarters(size=80)))

    return path


def test_an_image_is_moved_and_resized_with_the_mouse(tmp_path):
    run_in_app(transform_with_mouse, tmp_path)


def transform_with_mouse(app):
    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    images = app.workspace.images

    # Boş yere tıklamak seçmez, görsele tıklamak seçer, Esc bırakır.
    app.click(_at(app, page, 500, 200))
    assert not images.has_selection
    _select(app, page)
    assert app.workspace.image_panel.isVisible()
    app.key(Qt.Key.Key_Escape)
    app.settle()
    assert not images.has_selection and not app.state.can_undo

    # Seçilmemiş görsel de tek harekette taşınır.
    app.drag(_at(app, page, 150, 450), _at(app, page, 210, 420))
    app.settle()
    assert _bounds(app, page) == approx((160, 370, 360, 520), abs=2)
    assert images.has_selection and app.state.can_undo
    assert _commands(app) == 1

    # Köşe oranı korur, kenar yalnızca kendi yönünü değiştirir.
    left, bottom, right, top = _bounds(app, page)
    _select(app, page, 200, 420)
    app.drag(
        _at(app, page, right, bottom), _at(app, page, right - 60, bottom + 45)
    )
    app.settle()
    small = _bounds(app, page)
    assert (small[0], small[3]) == approx((left, top), abs=1)
    assert (small[2] - small[0]) / (small[3] - small[1]) == approx(
        4 / 3, abs=0.02
    )
    middle = (small[1] + small[3]) / 2
    app.drag(
        _at(app, page, small[2], middle), _at(app, page, small[2] + 50, middle)
    )
    app.settle()
    wide = _bounds(app, page)
    assert wide[2] == approx(small[2] + 50, abs=2)
    assert (wide[0], wide[1], wide[3]) == approx(
        (small[0], small[1], small[3]), abs=0.5
    )

    # Ok tuşları bir arada tek geçmiş adımıdır.
    steps = _commands(app)
    _select(app, page, 200, 480)
    app.key(Qt.Key.Key_Right)
    app.key(Qt.Key.Key_Right)
    app.key(Qt.Key.Key_Up, SHIFT)
    app.settle()
    moved = _bounds(app, page)
    assert moved == approx(
        (wide[0] + 2, wide[1] + 10, wide[2] + 2, wide[3] + 10), abs=0.1
    )
    assert _commands(app) == steps + 1

    for _ in range(steps + 1):
        app.key(Qt.Key.Key_Z, CTRL)
        app.settle()

    assert _bounds(app, page) == approx(BOUNDS)
    assert not app.page.has_unsaved_changes()


def test_dragging_is_abandoned_with_escape(tmp_path):
    run_in_app(abandon_drag, tmp_path)


def abandon_drag(app):
    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    _select(app, page)
    app.press(_at(app, page, 150, 450))
    app.move(_at(app, page, 300, 300))
    app.key(Qt.Key.Key_Escape)
    app.release(_at(app, page, 300, 300))
    app.settle()

    assert _bounds(app, page) == approx(BOUNDS)
    assert not app.state.can_undo and not app.page.has_unsaved_changes()


def test_commands_given_while_dragging_abandon_the_drag(tmp_path):
    run_in_app(command_while_dragging, tmp_path)


def command_while_dragging(app):
    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    images = app.workspace.images

    def start():
        _select(app, page)
        app.press(_at(app, page, 150, 450))
        app.move(_at(app, page, 300, 300))
        assert app.view.image_layer.is_dragging

    def finish():
        app.move(_at(app, page, 320, 280))
        app.release(_at(app, page, 320, 280))
        app.settle()
        assert not app.view.image_layer.is_dragging

    # Sürüklerken geri alma, sürüklemeden vazgeçmektir.
    _select(app, page)
    app.key(Qt.Key.Key_Right, SHIFT)
    app.settle()
    moved = _bounds(app, page)
    start()
    app.key(Qt.Key.Key_Z, CTRL)
    finish()
    assert images.has_selection and _bounds(app, page) == approx(moved)
    app.key(Qt.Key.Key_Z, CTRL)
    app.settle()
    assert _bounds(app, page) == approx(BOUNDS)

    start()
    app.key(Qt.Key.Key_Delete)
    finish()
    assert not _images(app, page) and not images.has_selection
    app.key(Qt.Key.Key_Z, CTRL)
    app.settle()
    assert _bounds(app, page) == approx(BOUNDS)

    # Yarım kalan taşıma dosyaya yazılmaz.
    app.key(Qt.Key.Key_Y, CTRL)
    app.key(Qt.Key.Key_Z, CTRL)
    app.settle()
    _select(app, page)
    app.key(Qt.Key.Key_Right, SHIFT)
    app.settle()
    moved = _bounds(app, page)
    start()
    app.key(Qt.Key.Key_S, CTRL)
    app.wait(app.workspace.popover.isVisible, "kaydetme kutusu")
    finish()
    assert _bounds(app, page) == approx(moved)


def test_lengths_typed_in_the_panel(tmp_path):
    run_in_app(type_lengths, tmp_path)


def type_lengths(app):
    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    _select(app, page)
    panel = app.workspace.image_panel
    panel._lock.setChecked(False)
    width = panel._boxes["width"]
    width.setFocus()

    def enter(text):
        width.selectAll()
        QTest.keyClicks(width, text)

    # Yazılmakta olan rakamı alanın kendisi, uygulananı belge geri alır.
    enter("35")
    QTest.keyClick(width, Qt.Key.Key_Z, CTRL)
    app.settle()
    assert width.text() != "35" and not app.state.can_undo

    enter("35")
    QTest.keyClick(width, Qt.Key.Key_Return)
    app.settle()
    assert _bounds(app, page)[2] == approx(100 + 35 * 72 / 25.4, abs=0.2)
    assert width.hasFocus()
    QTest.keyClick(width, Qt.Key.Key_Z, CTRL)
    app.settle()
    assert _bounds(app, page) == approx(BOUNDS)
    app.key(Qt.Key.Key_Y, CTRL)
    app.settle()

    # Onaylanmadan kaydedilen uzunluk dosyaya da yazılır.
    _select(app, page)
    width.setFocus()
    enter("50")
    result = app.save_in(app.folder, "sonuc")

    with pikepdf.open(result) as pdf:
        content = pdf.pages[0].Contents.read_bytes()

    assert _bounds(app, page)[2] == approx(100 + 50 * 72 / 25.4, abs=0.2)
    assert b"141.7" in content


def test_a_field_is_undone_step_by_step_and_kept_while_closing(tmp_path):
    run_in_app(undo_then_close, tmp_path)


def undo_then_close(app):
    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    _select(app, page)

    for _ in range(2):
        app.key(Qt.Key.Key_Right)
        app.settle()

    left = app.workspace.image_panel._boxes["x"]
    left.setFocus()

    # İlk geri alma seçimi kaldırır; ikincisi başka bir alana düşmez.
    for expected in (101, 100):
        QTest.keyClick(app.window.focusWidget(), Qt.Key.Key_Z, CTRL)
        app.settle()
        assert _bounds(app, page)[0] == approx(expected)

    _select(app, page)
    left.setFocus()
    left.selectAll()
    QTest.keyClicks(left, "20")
    asked = app.answer_leaving("save")
    app.window.close()
    popover = app.workspace.popover
    app.wait(popover.isVisible, "kaydetme kutusu")
    popover._folder = app.folder
    popover._other.setChecked(True)
    popover.name.setText("sonuc")
    popover._submit()
    app.wait(lambda: not app.window.isVisible(), "pencerenin kapanması")

    assert len(asked) == 1

    with pikepdf.open(app.folder / "sonuc.pdf") as pdf:
        content = pdf.pages[0].Contents.read_bytes()

    assert b"56.69" in content


SECOND = (80, 0, 0, 80, 400, 200)


def test_a_click_right_after_a_nudge_selects_the_next_image(tmp_path):
    run_in_app(click_after_nudge, tmp_path)


def click_after_nudge(app):
    """Tıklama, değişiklik beklerken, uygulanırken veya uygulandıktan hemen
    sonra gelebilir."""
    page = _open(
        app,
        picture_page(
            ("Im0", quarters(), PLACE), ("Im1", quarters(size=20), SECOND)
        ),
    )
    images = app.workspace.images

    for step, delay in enumerate((0, 0.2, 0.35, 0.4, 0.45, 0.5, 0.6, 1), 1):
        _select(app, page)
        QTest.keyClick(app.view, Qt.Key.Key_Right)

        if delay:
            app.pause(delay)

        app.click(_at(app, page, 440, 240))
        app.settle()
        assert images.has_selection, delay
        assert images._draft.selection.index == 1, delay
        assert _bounds(app, page)[0] == approx(100 + step, abs=0.1)
        # Seçilen görsel hemen düzenlenebilir; öbürü yerinde kalır.
        app.key(Qt.Key.Key_Up)
        app.settle()
        assert _bounds(app, page, 1)[1] == approx(200 + step, abs=0.1)
        assert _bounds(app, page)[0] == approx(100 + step, abs=0.1)


def test_commands_after_a_click_go_to_the_clicked_image(tmp_path):
    run_in_app(command_the_clicked_image, tmp_path)


def command_the_clicked_image(app):
    """Komut, tıklanan görsel daha seçilmemişken verilir: eski görselin
    değişikliği uygulanırken veya yenisi okunurken."""
    from pdf_reme.application.editing.image_layout import Alignment

    page = _open(
        app,
        picture_page(
            ("Im0", quarters(), PLACE), ("Im1", quarters(size=20), SECOND)
        ),
    )
    images = app.workspace.images
    commands = (
        lambda: app.key(Qt.Key.Key_Right),
        lambda: images.turn(1),
        lambda: images.flip(True),
        lambda: images.align(Alignment.LEFT),
        lambda: images._on_geometry("x", 300),
        lambda: images._on_geometry("width", 60),
        images.duplicate,
        lambda: app.key(Qt.Key.Key_Delete),
    )

    for is_committing in (True, False):
        for command in commands:
            _select(app, page)
            first, second = _bounds(app, page, 0), _bounds(app, page, 1)
            unchanged = _images(app, page)[1].placement
            app.key(Qt.Key.Key_Right)
            images.finish(None)
            assert images._is_committing

            if is_committing:
                app.click(_at(app, page, 440, 240))
            else:
                app.wait(lambda: not images._is_committing)
                images._choose_next(page, 1)

            # Yeni görsel daha seçilmedi.
            assert images._draft.selection.index == 0
            command()
            app.settle()

            # Eskisine yalnızca kendi kaydırması uygulanır.
            shifted = (first[0] + 1, first[1], first[2] + 1, first[3])
            assert _bounds(app, page, 0) == approx(shifted, abs=0.05)
            others = _images(app, page)[1:]
            assert [one.placement for one in others] != [unchanged]

            images.select(None)

            while app.state.can_undo:
                app.workspace.undo()
                app.settle()

            assert _bounds(app, page, 1) == approx(second, abs=0.05)

    # Geri alma, sırada bekleyen değişikliği de sayar.
    _select(app, page)
    images._choose_next(page, 1)
    images.nudge(1, 0)
    app.workspace.undo()
    assert images.is_choosing
    app.settle()
    assert app.state.can_redo
    assert _bounds(app, page, 1) == approx(second, abs=0.05)


def test_a_click_waits_for_the_changed_page_to_be_read(tmp_path):
    run_in_app(click_before_the_page_is_read, tmp_path)


def click_before_the_page_is_read(app):
    page = _open(
        app,
        picture_page(
            ("Im0", quarters(), PLACE), ("Im1", quarters(size=20), SECOND)
        ),
    )
    images = app.workspace.images

    # Yalnızca son tıklama geçerlidir.
    for spots, expected in (
        (((440, 240),), 1),
        (((440, 240), (30, 30)), None),
    ):
        _select(app, page)
        app.key(Qt.Key.Key_Right)
        images.finish(None)
        # Sayfanın okunması, tıklamaya kadar bekletilir.
        texts = app.view._texts
        texts._read_next = lambda: None
        app.wait(lambda: not images._is_committing)
        assert app.view.analysis_of(page) is None

        for spot in spots:
            app.click(_at(app, page, *spot))

        assert not images.has_selection
        del texts._read_next
        texts.restart()
        _images(app, page)
        app.settle()
        chosen = images._draft and images._draft.selection.index
        assert chosen == expected


def test_the_next_image_may_be_on_another_page(tmp_path):
    run_in_app(click_on_another_page, tmp_path)


def click_on_another_page(app):
    first = _open(
        app,
        picture_page(("Im0", quarters(), (200, 0, 0, 150, 100, 20))),
        picture_page(("Im0", quarters(), (200, 0, 0, 150, 100, 680))),
    )
    second = app.go_to(1)
    app.view.set_zoom(0.6)
    app.settle()
    _images(app, second)
    bar = app.view.verticalScrollBar()
    bar.setValue(bar.value() - app.view.viewport().height() // 2)
    app.settle()
    _select(app, first, 150, 60)
    app.key(Qt.Key.Key_Right)
    app.click(_at(app, second, 150, 760))
    app.settle()
    images = app.workspace.images
    assert images.has_selection
    assert images._draft.page.id == second
    assert _bounds(app, first)[0] == approx(101, abs=0.1)


def test_commands_given_while_an_image_is_applied_are_not_lost(tmp_path):
    run_in_app(queue_image_commands, tmp_path)


def queue_image_commands(app):
    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    images, workspace = app.workspace.images, app.workspace

    def nudge():
        """Değişikliği uygulanmaya başlamış halde bırakır."""
        _select(app, page)
        app.key(Qt.Key.Key_Right)
        images.finish(None)
        assert images._is_committing

    nudge()
    images.copy()
    app.settle()
    workspace.paste_image()
    app.settle()
    # Özgününün üstüne gelen kopya onay bekleyen bir taslaktır.
    assert images.mode.name == "INSERT"
    assert images.panel_view.pixels == (40, 40)
    app.key(Qt.Key.Key_Escape)
    app.settle()

    nudge()
    app.key(Qt.Key.Key_Escape)
    app.settle()
    assert not images.has_selection
    assert _bounds(app, page)[0] == approx(102, abs=0.1)

    nudge()
    workspace.undo()
    app.settle()
    assert _bounds(app, page)[0] == approx(102, abs=0.1)
    workspace.redo()
    app.settle()
    assert _bounds(app, page)[0] == approx(103, abs=0.1)

    nudge()
    images.start_crop()
    app.settle()
    assert images.mode.name == "CROP"
    app.key(Qt.Key.Key_Escape)
    app.key(Qt.Key.Key_Escape)
    app.settle()

    nudge()
    images.delete()
    app.settle()
    assert not _images(app, page)
    assert _commands(app) == 6


def test_what_an_exported_file_lost_is_told(tmp_path):
    run_in_app(export_with_loss, tmp_path)


def export_with_loss(app):
    from pdf_reme.application.editing.images import ExportMode
    from pdf_reme.presentation.editor import image_editing
    from pdf_reme.presentation.editor.controls import tr

    page = _open(
        app, picture_page(("Im0", quarters().convert("CMYK"), PLACE))
    )
    image_editing.pick_target = lambda *_: app.folder / "a.png"
    _select(app, page)
    app.workspace.images.export(ExportMode.ORIGINAL)
    app.settle()
    assert app.workspace.notice.isVisible()
    assert tr("edit.notice.lost_color_space") in _notice_text(app)


def _notice_text(app):
    from PySide6.QtWidgets import QLabel

    return " ".join(
        label.text() for label in app.workspace.notice.findChildren(QLabel)
    )


def test_an_untouched_document_has_nothing_to_save(tmp_path):
    run_in_app(close_untouched, tmp_path)


def close_untouched(app):
    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    assert not app.workspace.has_unsaved_changes

    _select(app, page)
    assert not app.workspace.has_unsaved_changes
    asked = app.answer_leaving("cancel")
    app.close()
    assert not asked


def test_every_selected_image_is_copied_or_says_why_not(tmp_path):
    run_in_app(copy_unusual, tmp_path)


def copy_unusual(app):
    wide = Image.new("L", (9000, 7200), 255)
    wide.paste(0, (0, 0, 4500, 7200))

    def clipped(pdf):
        picture_page(("Im0", quarters(), PLACE))(pdf)
        content = pdf.pages[-1].Contents.read_bytes()
        pdf.pages[-1].Contents = pdf.make_stream(
            b"q 110 410 m 290 410 l 200 540 l h W n " + content + b" Q"
        )

    page = _open(app, picture_page(("Im0", wide, PLACE)), clipped)
    _select(app, page)
    app.key(Qt.Key.Key_C, CTRL)
    app.settle()
    assert not app.workspace.notice.isVisible()
    app.key(Qt.Key.Key_V, CTRL)
    app.settle()
    assert app.workspace.images.panel_view.pixels == wide.size
    app.key(Qt.Key.Key_Escape)
    app.settle()

    # Kırpılarak gizlenen siyah yarı panoya da çıkmaz.
    _select(app, page, 250, 450)
    app.workspace.image_panel._crop.click()
    app.settle()
    app.drag(_at(app, page, 100, 475), _at(app, page, 200, 475))
    app.settle()
    app.key(Qt.Key.Key_Return)
    app.settle()
    app.key(Qt.Key.Key_C, CTRL)
    app.settle()
    copied = QApplication.clipboard().image()
    assert copied.width() > 4000
    assert copied.width() < copied.height()
    assert copied.pixelColor(10, 10).lightness() > 250

    page = app.go_to(1)
    _images(app, page)
    _select(app, page, 200, 450)
    app.key(Qt.Key.Key_C, CTRL)
    app.settle()
    assert app.workspace.notice.isVisible()


def test_an_image_is_turned_flipped_and_aligned_from_the_panel(tmp_path):
    run_in_app(use_panel, tmp_path)


def use_panel(app):
    from pdf_reme.application.editing.image_layout import Alignment

    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    panel = app.workspace.image_panel
    _select(app, page)

    # Panel, görselin belgedeki gerçek değerlerini gösterir.
    shown = app.workspace.images.panel_view
    assert shown.pixels == (40, 40) and not shown.has_transparency
    assert (shown.x, shown.y, shown.width, shown.height) == approx(
        (100, 842 - 550, 200, 150)
    )

    panel._turns[1].click()
    app.settle()
    assert _bounds(app, page) == approx((125, 375, 275, 575), abs=0.1)
    panel._flips[0].click()
    app.settle()
    matrix = _images(app, page)[0].placement.matrix
    assert matrix.a == approx(0, abs=1e-6) and matrix.d == approx(0, abs=1e-6)

    index = list(Alignment).index(Alignment.CENTER)
    panel._alignments[index].click()
    app.settle()
    left, _, right, _ = _bounds(app, page)
    assert (left + right) / 2 == approx(297.5, abs=0.1)

    # Art arda iki dönüş, kullanıcı durunca tek adım olur.
    steps = _commands(app)
    _select(app, page, 297, 450)
    panel._turns[0].click()
    panel._turns[0].click()
    app.settle()
    assert _commands(app) == steps + 1

    # Kilitli oranda genişlik, yüksekliği de değiştirir.
    _select(app, page, 297, 450)
    before = app.workspace.images.panel_view
    panel.geometry_changed.emit("width", before.width / 2)
    app.settle()
    after = app.workspace.images.panel_view
    assert (after.width, after.height) == approx(
        (before.width / 2, before.height / 2), rel=1e-3
    )


def test_an_image_is_cropped_and_the_crop_removed(tmp_path):
    run_in_app(crop_image, tmp_path)


def crop_image(app):
    from pdf_reme.presentation.editor.image_drafts import DraftMode

    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    images = app.workspace.images
    _select(app, page)

    # Vazgeçilen kırpma geçmişe girmez.
    app.workspace.image_panel._crop.click()
    assert images.mode is DraftMode.CROP
    app.drag(_at(app, page, 300, 475), _at(app, page, 250, 475))
    app.key(Qt.Key.Key_Escape)
    app.settle()
    assert _bounds(app, page) == approx(BOUNDS) and not app.state.can_undo

    _select(app, page)
    app.workspace.image_panel._crop.click()
    app.drag(_at(app, page, 300, 475), _at(app, page, 200, 475))
    app.settle()
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert _bounds(app, page) == approx((100, 400, 200, 550), abs=2)

    # Kırpma görselle birlikte taşınır ve geri alınmadan da kaldırılır.
    app.drag(_at(app, page, 150, 475), _at(app, page, 250, 375))
    app.settle()
    assert _bounds(app, page) == approx((200, 300, 300, 450), abs=3)
    panel = app.workspace.image_panel
    panel._crop.click()
    assert panel._clear_crop.isVisible()
    panel._clear_crop.click()
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert _bounds(app, page) == approx((200, 300, 400, 450), abs=3)


def test_an_image_is_replaced_and_deleted(tmp_path):
    run_in_app(replace_and_delete, tmp_path)


def replace_and_delete(app):
    from pdf_reme.application.editing.image_layout import FitMode
    from pdf_reme.presentation.editor import image_editing

    page = _open(
        app,
        picture_page(
            ("Im0", quarters(), PLACE),
            ("Im1", quarters(size=20), (80, 0, 0, 80, 400, 200)),
        ),
    )
    other = _bounds(app, page, 1)
    image_editing.pick_image = lambda _: _image_file(
        app, image=Image.new("RGB", (100, 100), "navy")
    )
    _select(app, page)
    app.workspace.image_panel._replace.click()
    app.settle()

    # Yeni görsel önce gösterilir; belge Uygula'ya kadar aynıdır.
    assert app.workspace.images.is_drafting and not app.state.can_undo
    assert app.workspace.images.panel_view.width == approx(150)
    app.workspace.images._choose_fit(FitMode.STRETCH)
    app.settle()
    app.workspace.image_panel._apply.click()
    app.settle()
    assert _bounds(app, page) == approx(BOUNDS, abs=0.1)
    assert app.workspace.images.panel_view.pixels == (100, 100)
    assert _bounds(app, page, 1) == other

    app.key(Qt.Key.Key_Delete)
    app.settle()
    assert len(_images(app, page)) == 1
    assert _bounds(app, page) == other
    assert app.state.page_count == 1
    app.key(Qt.Key.Key_Z, CTRL)
    app.settle()
    assert len(_images(app, page)) == 2


def test_an_image_is_inserted_by_clicking_dragging_and_dropping(tmp_path):
    run_in_app(insert_images, tmp_path)


def insert_images(app):
    from pdf_reme.presentation.editor import image_editing
    from pdf_reme.presentation.editor.page_view import Tool

    page = _open(app, text_page("Ust satir"))
    chosen = [_image_file(app)]
    image_editing.pick_image = lambda _: chosen[0]

    # Tıklanan yere kendi boyunda konur; Esc vazgeçer.
    app.workspace.choose_tool(Tool.IMAGE)
    app.settle()
    assert app.view.tool is Tool.IMAGE
    app.click(_at(app, page, 300, 400))
    app.settle()
    assert app.workspace.images.is_drafting
    assert app.view.tool is Tool.SELECT
    app.key(Qt.Key.Key_Escape)
    app.settle()
    assert not _images(app, page) and not app.state.can_undo

    # Sürüklemek ilk boyunu verir.
    app.workspace.choose_tool(Tool.IMAGE)
    app.settle()
    app.drag(_at(app, page, 200, 500), _at(app, page, 320, 380))
    app.settle()
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert _bounds(app, page) == approx((200, 380, 320, 500), abs=3)
    assert app.workspace.images.has_selection

    # Dosya seçilmezse araç bırakılır.
    chosen[0] = None
    app.workspace.choose_tool(Tool.IMAGE)
    app.settle()
    assert app.view.tool is Tool.SELECT

    # Dosya sayfaya bırakılır.
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(_image_file(app, "birak.png")))])
    spot = app.view.viewport().mapTo(
        app.page, _at(app, page, 450, 250).toPoint()
    )
    app.page.dropEvent(
        QDropEvent(
            QPointF(spot),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    app.settle()
    app.key(Qt.Key.Key_Return)
    app.settle()
    left, bottom, right, top = _bounds(app, page, 1)
    assert ((left + right) / 2, (bottom + top) / 2) == approx(
        (450, 250), abs=3
    )

    # Görsel olmayan dosya belgeyi değiştirmez, nedeni söylenir.
    broken = app.folder / "bozuk.png"
    broken.write_bytes(b"png degil")
    chosen[0] = broken
    app.workspace.choose_tool(Tool.IMAGE)
    app.settle()
    assert app.view.tool is Tool.SELECT and app.workspace.notice.isVisible()
    assert len(_images(app, page)) == 2


def test_an_image_is_duplicated_copied_and_pasted(tmp_path):
    run_in_app(copy_images, tmp_path)


def copy_images(app):
    page = _open(
        app, picture_page(("Im0", quarters(), PLACE)), text_page("Ikinci")
    )
    _select(app, page)
    app.key(Qt.Key.Key_D, CTRL)
    app.settle()
    first, second = _bounds(app, page), _bounds(app, page, 1)
    assert first == approx(BOUNDS)
    assert (second[2] - second[0], second[3] - second[1]) == approx((200, 150))
    assert app.state.page_count == 2

    # Başka sayfaya yapıştırılan kopya aynı yerdedir.
    app.key(Qt.Key.Key_C, CTRL)
    app.settle()
    other = app.go_to(1)
    app.key(Qt.Key.Key_V, CTRL)
    app.settle()
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert _bounds(app, other) == approx(second, abs=0.1)

    # Dışarıda kopyalanmış görsel de yapıştırılır.
    image = QImage(60, 30, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    QApplication.clipboard().setImage(image)
    app.key(Qt.Key.Key_V, CTRL)
    app.settle()
    assert app.workspace.images.panel_view.pixels == (60, 30)
    app.key(Qt.Key.Key_Escape)
    app.settle()
    assert len(_images(app, other)) == 1


def test_the_latest_copy_is_pasted_into_any_document(tmp_path):
    run_in_app(paste_between_documents, tmp_path)


def paste_between_documents(app):
    _open(
        app,
        picture_page(("Im0", quarters(size=1400), (0, 200, -150, 0, 300, 400))),
    )
    page = app.order[0]
    _select(app, page, 200, 450)
    app.key(Qt.Key.Key_C, CTRL)
    app.settle()
    mime = QApplication.clipboard().mimeData()
    kind = next(name for name in mime.formats() if "pdf-reme" in name)

    # Görsel başka belgeye küçülmeden ve sayfada durduğu yönde gider.
    app.answer_leaving("discard")
    app.open(write_document(app.folder / "ikinci.pdf", text_page("Ikinci")))
    other = app.go_to(0)
    app.key(Qt.Key.Key_V, CTRL)
    app.settle()
    assert app.workspace.images.panel_view.pixels == (1400, 1867)
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert len(_images(app, other)) == 1

    # Burada kopyalanan, sonra başka pencerede kopyalananın önüne geçmez.
    app.key(Qt.Key.Key_C, CTRL)
    app.settle()
    assert app.workspace.images._copied
    foreign = QMimeData()
    foreign.setData(kind, b"baska pencere")
    image = QImage(60, 30, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    foreign.setImageData(image)
    QApplication.clipboard().setMimeData(foreign)
    app.key(Qt.Key.Key_V, CTRL)
    app.settle()
    assert app.workspace.images.panel_view.pixels == (60, 30)


def test_covering_text_needs_consent(tmp_path):
    run_in_app(cover_text, tmp_path)


def cover_text(app):
    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    images = app.workspace.images

    # Yazının üstüne bırakılan görsel uygulanmaz; nedeni panelde yazar.
    app.drag(_at(app, page, 150, 450), _at(app, page, 150, 655))
    app.settle()
    assert images.panel_view.needs_consent and not app.state.can_undo
    assert app.workspace.image_panel._message.text()
    app.key(Qt.Key.Key_Escape)
    app.settle()
    assert _bounds(app, page) == approx(BOUNDS) and not app.state.can_undo

    app.drag(_at(app, page, 150, 450), _at(app, page, 150, 655))
    app.settle()
    app.workspace.image_panel._apply.click()
    app.settle()
    assert app.state.can_undo
    assert _bounds(app, page)[1] == approx(605, abs=8)


def test_images_are_edited_on_a_rotated_and_zoomed_page(tmp_path):
    run_in_app(edit_rotated, tmp_path)


def edit_rotated(app):
    page = _open(app, picture_page(("Im0", quarters(), PLACE), rotation=90))
    app.workspace._step_zoom(1)
    app.settle()
    place = _place(app, page)
    center = app.view.image_layer.outline(place, 0).boundingRect().center()

    # Ekranda sağa sürüklenen görsel, yan dönmüş sayfada yukarı taşınır.
    app.drag(center, center + QPointF(40, 0))
    app.settle()
    assert _bounds(app, page) == approx(
        (100, 400 + 40 / place.scale, 300, 550 + 40 / place.scale), abs=3
    )


def test_images_are_exported_without_overwriting(tmp_path):
    run_in_app(export_images, tmp_path)


def export_images(app):
    from pdf_reme.application.editing.images import ExportMode
    from pdf_reme.presentation.editor import image_editing

    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    target = app.folder / "disari.png"
    image_editing.pick_target = lambda *_: target
    _select(app, page)
    app.workspace.images.export(ExportMode.ORIGINAL)
    app.settle()

    with Image.open(target) as image:
        assert image.size == (40, 40)
        assert image.convert("RGB").tobytes() == quarters().tobytes()

    # Var olan dosya korunur ve kullanıcıya söylenir.
    content = target.read_bytes()
    app.workspace.images.export(ExportMode.VISIBLE)
    app.settle()
    assert target.read_bytes() == content
    assert app.workspace.notice.isVisible()
    assert not app.state.can_undo


def test_the_image_behind_is_reached_from_the_menu(tmp_path):
    run_in_app(select_behind, tmp_path)


def select_behind(app):
    page = _open(
        app,
        picture_page(
            ("Im0", quarters(), PLACE),
            ("Im1", quarters(size=20), (80, 0, 0, 80, 150, 430)),
        ),
    )
    _select(app, page, 190, 470)
    images = app.workspace.images
    assert images._draft.selection.index == 1

    QTest.mouseClick(
        app.view.viewport(),
        Qt.MouseButton.RightButton,
        Qt.KeyboardModifier.NoModifier,
        _at(app, page, 190, 470).toPoint(),
    )
    menu = app.qt.activePopupWidget()
    next(
        action
        for action in menu.actions()
        if action.text() == "Arkadaki görseli seç"
    ).trigger()
    menu.close()
    app.settle()
    assert images._draft.selection.index == 0


def test_text_images_and_pages_share_one_history(tmp_path):
    run_in_app(edit_everything, tmp_path)


def edit_everything(app):
    from pdf_reme.presentation.editor import image_editing
    from pdf_reme.presentation.editor.page_view import Tool

    page = _open(
        app,
        picture_page(
            ("Im0", quarters(), PLACE), lines=((740, "Yillik rapor ozeti"),)
        ),
        text_page("Kalan sayfa"),
        text_page("Silinecek sayfa"),
    )
    workspace = app.workspace
    image_editing.pick_image = lambda _: _image_file(app)

    workspace.choose_tool(Tool.EDIT)
    app.replace_word(page, "rapor", "ozet")
    workspace.choose_tool(Tool.SELECT)
    app.drag(_at(app, page, 150, 450), _at(app, page, 200, 400))
    app.settle()
    workspace.rotate(90)
    app.settle()
    workspace.rotate(-90)
    app.settle()

    workspace.choose_tool(Tool.IMAGE)
    app.settle()
    app.drag(_at(app, page, 400, 250), _at(app, page, 500, 150))
    app.key(Qt.Key.Key_Return)
    app.settle()
    _, bottom, right, _ = _bounds(app, page, 1)
    app.drag(
        _at(app, page, right, bottom), _at(app, page, right - 40, bottom + 40)
    )
    app.settle()
    assert _bounds(app, page, 1)[2] == approx(right - 40, abs=3)

    workspace.choose_tool(Tool.EDIT)
    app.select_word(page, "ozeti")
    app.key(Qt.Key.Key_Delete)
    app.settle()
    workspace.choose_tool(Tool.SELECT)
    _select(app, page, 200, 400)
    workspace.image_panel._crop.click()
    old = _bounds(app, page)
    middle = (old[1] + old[3]) / 2
    app.drag(
        _at(app, page, old[2], middle), _at(app, page, old[2] - 80, middle)
    )
    app.settle()
    app.key(Qt.Key.Key_Return)
    app.settle()
    app.key(Qt.Key.Key_Escape)
    workspace.duplicate()
    app.settle()
    copy = app.order[1]
    assert copy != page

    app.go_to(1)
    _images(app, copy)
    original = _bounds(app, page), app.text(page)
    _select(app, copy, 200, 400)
    workspace.image_panel._replace.click()
    app.settle()
    workspace.image_panel._apply.click()
    app.settle()
    assert workspace.images.panel_view.pixels == (80, 80)
    assert (_bounds(app, page), app.text(page)) == original

    app.key(Qt.Key.Key_Escape)
    app.go_to(3)
    workspace.delete_pages()
    app.settle()
    assert app.state.page_count == 3

    app.go_to(0)
    final = app.order, _bounds(app, page), app.text(page)
    steps = _commands(app)
    assert steps == 11
    assert (app.order, _bounds(app, page), app.text(page)) == final

    saved = app.save_in(app.folder, "sonuc")
    with pikepdf.open(saved) as pdf:
        assert len(pdf.pages) == 3
        assert [len(one.obj.Resources.get("/XObject", {})) for one in
                pdf.pages] == [2, 2, 0]

    for _ in range(steps):
        workspace.undo()

    app.settle()
    assert _bounds(app, page) == approx(BOUNDS)
    assert app.text(page).startswith("Yillik rapor ozeti")
    assert not app.state.can_undo


def test_commands_given_while_typing_wait_for_their_turn(tmp_path):
    run_in_app(queue_commands, tmp_path)


def queue_commands(app):
    from pdf_reme.presentation.editor.page_view import Tool

    page = _open(app, text_page("Toplam gider tutar"), text_page("Ikinci"))
    workspace = app.workspace
    workspace.choose_tool(Tool.EDIT)

    # Enter'dan hemen sonra verilen komutlar sırasıyla uygulanır.
    app.select_word(page, "gider")
    app.type("tutar")
    app.key(Qt.Key.Key_Return)
    workspace.rotate(90)
    workspace.rotate(90)
    workspace.duplicate()
    app.settle()
    assert "Toplam tutar tutar" in app.text(page)
    assert app.state.pages[page].geometry.rotation == 180
    assert app.state.page_count == 3
    assert _commands(app) == 4

    # Bekletilen iş uygulanamazsa ardındaki komutlar düşer ve söylenir.
    for _ in range(4):
        workspace.undo()

    app.settle()
    app.select_word(page, "Toplam")
    app.type("tomTopaltom" * 12)
    app.key(Qt.Key.Key_Return)
    workspace.delete_pages()
    app.settle()
    assert app.state.page_count == 2
    assert app.view.draft is not None and app.view.draft.error is not None
    app.key(Qt.Key.Key_Escape)
    app.settle()
    assert app.state.page_count == 2
