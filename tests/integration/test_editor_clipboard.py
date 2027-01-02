"""Düzenleyicide metin ve görsellerin seçilmesi, kopyalanması, kesilmesi ve
yapıştırılması."""

from types import SimpleNamespace

import pikepdf
import pytest
from editing_samples import add_page, text_page, write_document
from editor_app import CTRL, SHIFT, run_in_app
from image_samples import picture_page, quarters
from pikepdf import Dictionary, Name
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

PLACE = (200, 0, 0, 150, 100, 400)
OTHER_PLACE = (150, 0, 0, 100, 380, 200)


def _open(app, *builders, name="belge.pdf"):
    app.answer_leaving("discard")
    app.open(write_document(app.folder / name, *builders))
    page = app.go_to(0)
    app.layout(page)
    app.view.setFocus()

    return page


def _select(app, page, word):
    """Sözcüğü üzerinde sürükleyerek seçer."""
    area = app.area(page, app.find(page, word))
    app.drag(
        QPointF(area.left() + 1, area.center().y()),
        QPointF(area.right() - 1, area.center().y()),
    )
    assert app.workspace.text.selected_text == word


def _clipboard():
    return QApplication.clipboard().text()


def _put(**kinds):
    """Başka bir programın kopyaladığı içerik."""
    mime = QMimeData()

    for kind, value in kinds.items():
        getattr(mime, f"set{kind}")(value)

    QApplication.clipboard().setMimeData(mime)


def _message(app):
    notice = app.workspace.notice

    return notice.text if notice.isVisible() else ""


def _tr(key):
    from pdf_reme.presentation.editor.controls import tr

    return tr(key)


def _images(app, page):
    app.wait(lambda: app.view.analysis_of(page), "sayfa çözümlemesi")

    return app.view.analysis_of(page).images


def _middle(app, page, x, y):
    from pdf_reme.domain.document.geometry import Point

    return app.view._place_of(app.state.pages[page]).map(Point(x, y))


def _click_image(app, page, place=PLACE):
    app.click(
        _middle(app, page, place[4] + place[0] / 2, place[5] + place[3] / 2)
    )


def _bottom_left(app, page):
    """Görsellerin sol alt köşeleri."""
    return [
        (round(box.left), round(box.bottom))
        for image in _images(app, page)
        for box in [image.placement.outline.bounds]
    ]


def _press(app, *keys):
    """Arada beklemeden art arda basılan Ctrl kısayolları."""
    for key in keys:
        QTest.keyClick(app.qt.focusWidget(), key, CTRL)

    app.settle()


# ----------------------------------------------------------------------
# Metin


def test_text_is_selected_and_copied_over_lines(tmp_path):
    run_in_app(copy_lines, tmp_path)


def copy_lines(app):
    page = _open(app, text_page("Ilık İzmir günü", "Şık çağrı söz", "Üç"))
    text = app.workspace.text
    first = app.area(page, app.find(page, "İzmir"))
    last = app.area(page, app.find(page, "çağrı"))
    app.drag(
        QPointF(first.left() + 1, first.center().y()),
        QPointF(last.right() - 1, last.center().y()),
    )
    app.key(Qt.Key.Key_C, CTRL)
    assert _clipboard() == "İzmir günü\nŞık çağrı"
    assert not text.can_edit
    assert text.can_delete

    # Çok satırlı seçimde yazmak metnin yerine geçmez.
    app.type("x")
    assert not text.is_drafting
    assert app.state.order and not app.state.can_undo

    app.key(Qt.Key.Key_Escape)
    assert not text.has_selection
    app.key(Qt.Key.Key_A, CTRL)
    app.key(Qt.Key.Key_C, CTRL)
    assert _clipboard() == "Ilık İzmir günü\nŞık çağrı söz\nÜç"


def test_text_is_selected_with_the_keyboard(tmp_path):
    run_in_app(select_with_keys, tmp_path)


def select_with_keys(app):
    page = _open(
        app,
        picture_page(
            ("Im0", quarters(), PLACE), ("Im1", quarters(), OTHER_PLACE)
        ),
    )
    workspace = app.workspace
    text, images = workspace.text, workspace.images
    words = app.text(page).split()
    app.key(Qt.Key.Key_Return)
    assert text.selected_text == words[0]
    app.key(Qt.Key.Key_Right, SHIFT)
    assert text.selected_text == " ".join(words[:2])
    app.key(Qt.Key.Key_Left, SHIFT)
    assert text.selected_text == words[0]
    app.key(Qt.Key.Key_Escape)

    app.key(Qt.Key.Key_Return, SHIFT)
    app.settle()
    assert not text.has_selection
    chosen = images._draft.selection.index
    app.key(Qt.Key.Key_Tab)
    app.settle()
    assert images._draft.selection.index == chosen + 1
    app.key(Qt.Key.Key_Backtab, SHIFT)
    app.settle()
    assert images._draft.selection.index == chosen
    # İlk görselden öncesi yoktur: odak tuvalde hapsolmaz.
    assert app.view.hasFocus() or app.view.input.hasFocus()
    app.key(Qt.Key.Key_Backtab, SHIFT)
    assert not app.view.input.hasFocus()


def test_cut_text_is_deleted_only_after_it_is_copied(tmp_path):
    run_in_app(cut_text, tmp_path)


def cut_text(app):
    from pdf_reme.presentation.editor import clipboard

    page = _open(app, text_page("Ankara İstanbul Bursa", "İkinci satır"))
    write = clipboard.write_text
    clipboard.write_text = lambda _: False
    _select(app, page, "İstanbul")
    app.key(Qt.Key.Key_X, CTRL)
    app.settle()
    assert "İstanbul" in app.text(page)
    assert not app.state.can_undo
    assert _message(app) == _tr("edit.notice.copy_failed")

    clipboard.write_text = write
    app.key(Qt.Key.Key_X, CTRL)
    app.settle()
    assert _clipboard() == "İstanbul"
    assert "İstanbul" not in app.text(page)
    app.key(Qt.Key.Key_Z, CTRL)
    app.settle()
    assert "Ankara İstanbul Bursa" in app.text(page)

    app.key(Qt.Key.Key_A, CTRL)
    app.key(Qt.Key.Key_X, CTRL)
    app.settle()
    assert _clipboard() == "Ankara İstanbul Bursa\nİkinci satır"
    assert not app.text(page).strip()


def test_panel_shortcuts_work_on_the_text_being_written(tmp_path):
    run_in_app(cut_from_the_panel, tmp_path)


def cut_from_the_panel(app):
    page = _open(app, text_page("Ankara İstanbul Bursa"))
    workspace, text = app.workspace, app.workspace.text
    QApplication.clipboard().setText("eski")
    _select(app, page, "İstanbul")
    app.type("Bursa")
    workspace.text_panel._bold.setFocus()

    # Kutuda seçim yokken belgedeki özgün sözcük de kopyalanmaz, silinmez.
    _press(app, Qt.Key.Key_C, Qt.Key.Key_X)
    assert _clipboard() == "eski"
    assert text.is_drafting and app.view.input.toPlainText() == "Bursa"
    assert app.text(page) == "Ankara İstanbul Bursa"

    app.view.input.selectAll()
    _press(app, Qt.Key.Key_X)
    assert _clipboard() == "Bursa"
    assert text.is_drafting and app.view.input.toPlainText() == ""
    assert app.text(page) == "Ankara İstanbul Bursa"


def test_text_is_pasted_into_a_selection_or_a_new_box(tmp_path):
    run_in_app(paste_text, tmp_path)


def paste_text(app):
    from pdf_reme.presentation.editor.page_view import Tool

    page = _open(app, text_page("Ankara İstanbul Bursa"))
    text = app.workspace.text
    _put(Text="Bursa", Html="<b>Bursa</b><img src='http://127.0.0.1/x'>")
    _select(app, page, "Ankara")
    app.key(Qt.Key.Key_V, CTRL)
    assert text.is_drafting
    assert _message(app) == _tr("edit.notice.pasted_plain")
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert app.text(page) == "Bursa İstanbul Bursa"

    # Seçim yokken yeni bir kutuya girer; uzun satırlar sayfaya sığar.
    app.key(Qt.Key.Key_Escape)
    _put(Text="Uzun bir satır. " * 20 + "\r\nSon\tsatır")
    app.key(Qt.Key.Key_V, CTRL)
    assert text.is_multiline
    app.key(Qt.Key.Key_Return, CTRL)
    app.settle()
    assert not text.is_drafting, text.panel_view
    lines = app.text(page).splitlines()
    assert lines[-1].split() == ["Son", "satır"]
    assert " ".join(lines).count("Uzun bir satır.") == 20
    width = app.state.pages[page].geometry.display_size[0]
    boxes = [
        glyph.quad.bounds
        for line in app.layout(page).lines
        for glyph in line.glyphs
    ]
    assert min(box.left for box in boxes) >= 0
    assert max(box.right for box in boxes) <= width
    app.key(Qt.Key.Key_Z, CTRL)
    app.settle()
    assert app.text(page) == "Bursa İstanbul Bursa"
    assert app.view.tool is Tool.SELECT


def test_only_text_and_images_are_pasted(tmp_path):
    run_in_app(paste_unsupported, tmp_path)


def paste_unsupported(app):
    _open(app, text_page("Ankara"))
    text, images = app.workspace.text, app.workspace.images
    program = app.folder / "betik.bat"
    program.write_text("exit", encoding="ascii")

    for content in (
        {"Html": "<script>alert(1)</script>"},
        {"Urls": [QUrl.fromLocalFile(str(program))]},
        {"Urls": [QUrl("http://127.0.0.1/resim.png")]},
        {"Text": " \n\t"},
    ):
        _put(**content)
        app.key(Qt.Key.Key_V, CTRL)
        app.settle()
        assert not text.is_drafting, content
        assert not images.is_drafting, content
        assert _message(app), content

    # Tarayıcıdan kopyalanan bağlantının metni yapıştırılır.
    link = {"Text": "Bağlantı adı", "Urls": [QUrl("http://127.0.0.1/a")]}
    _put(**link)
    app.key(Qt.Key.Key_V, CTRL)
    app.settle()
    assert app.view.input.toPlainText() == "Bağlantı adı"

    # Yazarken görsel yapıştırılamaz; nedeni söylenir, yazılan kalır.
    _put(ImageData=QImage(4, 4, QImage.Format.Format_RGB32))
    app.key(Qt.Key.Key_V, CTRL)
    assert _message(app) == _tr("edit.notice.paste_only_text")
    assert app.view.input.toPlainText() == "Bağlantı adı"
    app.key(Qt.Key.Key_Escape)

    app.workspace.manage_pages(True)
    app.key(Qt.Key.Key_V, CTRL)
    assert _message(app) == _tr("edit.notice.paste_on_page")
    assert not app.state.can_undo


def _unmapped_page(pdf):
    """Harflerinin Unicode karşılığı belgede yazmayan yazı."""
    font = Dictionary(
        Type=Name.Font,
        Subtype=Name.Type1,
        BaseFont=Name.Bilinmeyen,
        FirstChar=65,
        LastChar=66,
        Widths=[500, 500],
        Encoding=Dictionary(Differences=[65, Name.g1, Name.g2]),
    )
    add_page(
        pdf,
        b"BT /F1 20 Tf 100 700 Td (ABAB) Tj ET",
        F1=pdf.make_indirect(font),
    )


def test_unreadable_text_is_not_copied(tmp_path):
    run_in_app(copy_unreadable, tmp_path)


def copy_unreadable(app):
    page = _open(app, _unmapped_page)
    _put(Text="eski")
    app.key(Qt.Key.Key_A, CTRL)
    assert app.workspace.text.has_selection
    app.key(Qt.Key.Key_X, CTRL)
    app.settle()
    assert _clipboard() == "eski"
    assert _message(app) in (
        _tr("edit.notice.copy_unreadable"),
        _tr("edit.notice.cannot_cut"),
    )
    app.key(Qt.Key.Key_C, CTRL)
    assert _clipboard() == "eski"
    assert _message(app) == _tr("edit.notice.copy_unreadable")
    assert app.layout(page).lines


@pytest.mark.parametrize("is_allowed", [False, True])
def test_the_owner_can_forbid_copying(tmp_path, is_allowed):
    run_in_app(
        copy_permitted if is_allowed else copy_forbidden,
        tmp_path,
    )


def copy_permitted(app):
    _copy_from_encrypted(app, is_allowed=True)


def copy_forbidden(app):
    _copy_from_encrypted(app, is_allowed=False)


def _copy_from_encrypted(app, *, is_allowed):
    from pdf_reme.presentation import encrypted_pdf_resolver

    plain = write_document(
        app.folder / "düz.pdf",
        text_page("Ankara İstanbul"),
        picture_page(("Im0", quarters(), PLACE)),
    )
    path = app.folder / "parolalı.pdf"

    with pikepdf.open(plain) as pdf:
        pdf.save(
            path,
            encryption=pikepdf.Encryption(
                user="aç",
                owner="sahip",
                allow=pikepdf.Permissions(extract=is_allowed),
            ),
        )

    encrypted_pdf_resolver.EncryptedPdfPasswordDialog.prompt = staticmethod(
        lambda *_, **__: "aç"
    )
    app.answer_leaving("discard")
    app.open(path)
    page = app.go_to(0)
    _put(Text="eski")
    _select(app, page, "Ankara")
    app.key(Qt.Key.Key_C, CTRL)
    assert _clipboard() == ("Ankara" if is_allowed else "eski")
    assert (_message(app) == "") is is_allowed
    app.key(Qt.Key.Key_X, CTRL)
    app.settle()
    assert ("Ankara" in app.text(page)) is not is_allowed

    second = app.go_to(1)
    app.key(Qt.Key.Key_Escape)
    _images(app, second)
    _click_image(app, second)
    app.settle()
    app.key(Qt.Key.Key_X, CTRL)
    app.settle()
    assert QApplication.clipboard().mimeData().hasImage() is is_allowed
    assert len(_images(app, second)) == (0 if is_allowed else 1)


# ----------------------------------------------------------------------
# Görseller


def test_images_are_cut_and_pasted_repeatedly(tmp_path):
    run_in_app(cut_images, tmp_path)


def cut_images(app):
    from pdf_reme.presentation.editor import clipboard

    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    images = app.workspace.images
    write = clipboard.write_image
    clipboard.write_image = lambda *_: False
    _images(app, page)
    _click_image(app, page)
    app.settle()
    app.key(Qt.Key.Key_X, CTRL)
    app.settle()
    assert len(_images(app, page)) == 1
    assert _message(app) == _tr("edit.notice.copy_failed")

    clipboard.write_image = write
    app.key(Qt.Key.Key_X, CTRL)
    app.settle()
    assert _images(app, page) == ()

    # Kesilen, önce eski yerine; sonrakiler yanına yapıştırılır.
    for _ in range(3):
        app.key(Qt.Key.Key_V, CTRL)
        app.settle()
        assert images.is_drafting

    app.key(Qt.Key.Key_Return)
    app.settle()
    places = _bottom_left(app, page)
    assert places[0] == (100, 400)
    assert len(set(places)) == 3

    for _ in range(4):
        app.key(Qt.Key.Key_Z, CTRL)
        app.settle()

    assert _bottom_left(app, page) == [(100, 400)]


def test_an_image_still_being_copied_is_the_one_pasted(tmp_path):
    run_in_app(paste_without_waiting, tmp_path)


def paste_without_waiting(app):
    from pdf_reme.presentation.editor import clipboard

    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    workspace, images = app.workspace, app.workspace.images
    _images(app, page)

    for first, count in ((Qt.Key.Key_C, 2), (Qt.Key.Key_X, 1)):
        QApplication.clipboard().setText("eski")
        _click_image(app, page)
        app.settle()
        _press(app, first, Qt.Key.Key_V)
        assert images.is_drafting and not workspace.text.is_drafting
        app.key(Qt.Key.Key_Return)
        app.settle()
        assert len(_images(app, page)) == count
        app.key(Qt.Key.Key_Escape)

        while app.state.can_undo:
            app.key(Qt.Key.Key_Z, CTRL)
            app.settle()

    # Panoya yazılamayan görselin yerine eskisi de yapıştırılmaz.
    clipboard.write_image = lambda *_: False
    QApplication.clipboard().setText("eski")
    _click_image(app, page)
    app.settle()
    _press(app, Qt.Key.Key_X, Qt.Key.Key_V)
    assert _message(app) == _tr("edit.notice.copy_failed")
    assert not images.is_drafting and not workspace.text.is_drafting
    assert len(_images(app, page)) == 1


def test_an_image_is_not_duplicated_while_typing_elsewhere(tmp_path):
    run_in_app(duplicate_from_a_field, tmp_path)


def duplicate_from_a_field(app):
    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    _images(app, page)
    _click_image(app, page)
    app.settle()
    _press(app, Qt.Key.Key_F, Qt.Key.Key_D)
    assert len(_images(app, page)) == 1
    app.view.setFocus()
    _press(app, Qt.Key.Key_D)
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert len(_images(app, page)) == 2


def test_a_copy_outlives_its_document(tmp_path):
    run_in_app(paste_into_another_document, tmp_path)


def paste_into_another_document(app):
    page = _open(app, picture_page(("Im0", quarters(), PLACE)))
    _images(app, page)
    _click_image(app, page)
    app.settle()
    app.key(Qt.Key.Key_C, CTRL)
    app.settle()
    page = _open(app, text_page("Başka"), name="öbür.pdf")
    app.key(Qt.Key.Key_V, CTRL)
    app.settle()
    app.key(Qt.Key.Key_Return)
    app.settle()
    assert len(_images(app, page)) == 1


def test_invalid_and_huge_images_are_refused(tmp_path):
    run_in_app(paste_bad_images, tmp_path)


def paste_bad_images(app):
    from pdf_reme.presentation.editor import clipboard

    _open(app, text_page("Ankara"))

    # Windows, hiç dokunulmamış pano için veri nesnesi vermez.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            clipboard.QGuiApplication,
            "clipboard",
            lambda: SimpleNamespace(mimeData=lambda: None),
        )
        app.key(Qt.Key.Key_V, CTRL)
        app.settle()

    assert _message(app) == _tr("edit.notice.nothing_to_paste")

    _put(ImageData=QImage())
    app.key(Qt.Key.Key_V, CTRL)
    app.settle()
    assert _message(app) in (
        _tr("edit.image.refusal.image_unreadable"),
        _tr("edit.notice.nothing_to_paste"),
    )

    huge = QImage(8_001, 8_000, QImage.Format.Format_Grayscale8)
    huge.fill(QColor("white"))
    _put(ImageData=huge)
    app.key(Qt.Key.Key_V, CTRL)
    app.settle()
    assert _message(app) == _tr("edit.image.refusal.image_too_large")
    assert not app.workspace.images.is_drafting


def test_a_click_while_an_image_is_deleted_is_not_lost(tmp_path):
    run_in_app(click_while_deleting, tmp_path)


def click_while_deleting(app):
    page = _open(
        app,
        picture_page(
            ("Im0", quarters(), PLACE), ("Im1", quarters(), OTHER_PLACE)
        ),
    )
    images = app.workspace.images
    _images(app, page)
    _click_image(app, page)
    app.settle()
    images.delete()
    assert app.view.is_locked
    app.press(_middle(app, page, 455, 250))
    app.release(_middle(app, page, 455, 250))
    app.settle()
    app.wait(lambda: images.has_selection, "öbür görselin seçilmesi")
    assert _bottom_left(app, page) == [(380, 200)]
    assert images._draft.selection.index == 0

    # Silinen görselin kendisine yapılan tıklama yinelenmez.
    app.key(Qt.Key.Key_Z, CTRL)
    app.settle()
    _images(app, page)
    _click_image(app, page)
    app.settle()
    images.delete()
    app.press(_middle(app, page, 200, 475))
    app.release(_middle(app, page, 200, 475))
    app.settle()
    app.pause(0.3)
    assert not images.has_selection
    assert not app.workspace.text.has_selection


def test_a_long_selection_is_measured_and_read_once(tmp_path):
    """Yoğun sayfada tümünü seçip gezinmek ve kopyalamak, seçimi her çizimde
    baştan okursa arayüzü kilitler."""
    run_in_app(select_everything, tmp_path)


def select_everything(app):
    line = "uzun bir satırın sözcükleri"
    page = _open(app, text_page(*[line] * 12, leading=20))
    layout = app.layout(page)
    measured, read = [], []
    _count_calls(layout, "selection_box", measured)
    _count_calls(layout, "lines_of", read)
    app.key(Qt.Key.Key_A, CTRL)
    app.settle()
    assert app.workspace.text.has_selection
    bar = app.view.verticalScrollBar()

    for value in (40, 80, 0):
        bar.setValue(value)
        app.pause(0.05)

    assert len(measured) == 1
    read.clear()
    app.key(Qt.Key.Key_C, CTRL)
    app.key(Qt.Key.Key_C, CTRL)
    assert _clipboard() == "\n".join([line] * 12)
    assert len(read) == 1
    # Uzun seçimin yalnızca başı söylenir.
    told = app.view.accessibleDescription()
    assert line in told
    assert "…" in told
    assert len(told) < 300


def _count_calls(layout, name, calls):
    call = getattr(layout, name)

    def counted(selection):
        calls.append(selection)

        return call(selection)

    setattr(layout, name, counted)
