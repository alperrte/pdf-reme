"""Belgenin açılması, bırakılması ve kapatılması."""

import threading
from pathlib import Path

import pikepdf
from editing_samples import text_page, write_document
from editor_app import CTRL, run_in_app
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

_PASSWORD = "açşifre"


def _locked(folder, pages=6):
    target = folder / "kilitli.pdf"
    plain = write_document(
        folder / "düz.pdf",
        *[text_page(f"Sayfa {number}") for number in range(pages)],
    )

    with pikepdf.open(plain) as pdf:
        pdf.save(
            target,
            encryption=pikepdf.Encryption(user=_PASSWORD, owner=_PASSWORD),
        )

    return target


def _signed(folder):
    plain = write_document(folder / "imzasız.pdf", text_page("Metin"))
    target = folder / "imzalı.pdf"

    with pikepdf.open(plain) as pdf:
        value = pikepdf.Dictionary(
            Type=pikepdf.Name.Sig,
            ByteRange=[0, 10, 20, 10],
            Contents=pikepdf.String(bytes(16)),
        )
        field = pikepdf.Dictionary(
            FT=pikepdf.Name.Sig, T=pikepdf.String("imza"), V=value
        )
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=[field])
        pdf.save(target)

    return target


def _save_warnings(app):
    """Kaydetme kutusunda görünen uyarılar."""
    popover = app.workspace.popover
    popover.open("çıktı")
    app.settle()
    shown = [
        label
        for label in popover.findChildren(QLabel, "editorNote")
        if label.isVisible()
    ]
    # Uzun uyarının hiçbir satırı kesilmez.
    assert all(
        label.height() >= label.heightForWidth(label.width())
        for label in shown
    )
    popover.hide()

    return [label.text() for label in shown]


def _answer_password(answer):
    from pdf_reme.presentation.widgets.encrypted_pdf_password_dialog import (
        EncryptedPdfPasswordDialog,
    )

    EncryptedPdfPasswordDialog.prompt = staticmethod(
        lambda parent, *, path, file_name: answer
    )


def _shown(app):
    return app.page._stack.currentIndex() != 0


def test_a_locked_document_is_edited_on_a_copy_deleted_afterwards(tmp_path):
    run_in_app(edit_a_locked_document, tmp_path)


def edit_a_locked_document(app):
    source = _locked(app.folder)
    before = source.read_bytes()
    _answer_password(_PASSWORD)

    app.open(source)
    assert app.state.page_count == 6
    copy = Path(app.page._resolver.resolve(str(source)))
    assert copy != source and copy.exists()

    app.workspace.close_requested.emit()
    app.wait(lambda: not copy.exists(), "şifresiz kopyanın silinmesi")
    assert not _shown(app)
    assert source.read_bytes() == before


def test_cancelling_the_password_opens_nothing(tmp_path):
    run_in_app(cancel_the_password, tmp_path)


def cancel_the_password(app):
    _answer_password(None)
    app.open(_locked(app.folder))
    assert app.workspace is None and not _shown(app)


def test_losing_a_signature_is_announced_at_opening(tmp_path):
    run_in_app(open_signed_documents, tmp_path)


def open_signed_documents(app):
    from pdf_reme.presentation.editor.controls import tr

    plain = write_document(app.folder / "düz.pdf", text_page("Metin"))
    beside = write_document(app.folder / "ayrık.pdf", text_page("Metin"))
    Path(f"{beside}.p7s").write_bytes(b"imza")
    detached = tr("tool.signature.detached", name="ayrık.pdf.p7s")

    for path, announced, warnings in (
        (plain, "", []),
        (
            _signed(app.folder),
            # Metnin neden düzenlenemediğini de söyler.
            tr("edit.restricted.signed"),
            [tr("tool.signature.embedded")],
        ),
        (beside, detached, [detached]),
    ):
        app.open(path)
        assert app.workspace.notice.text == announced, path.name

        # Bildirim kısa sürede kapanır; uyarı kaydederken de görünür.
        app.workspace.notice.hide()
        assert _save_warnings(app) == warnings, path.name


def test_losing_the_signature_of_inserted_pages_is_announced(tmp_path):
    run_in_app(insert_signed_pages, tmp_path)


def insert_signed_pages(app):
    from pdf_reme.presentation.editor.controls import tr
    from pdf_reme.presentation.i18n import get_language_manager
    from pdf_reme.presentation.pages import edit_page

    def insert(path):
        edit_page.PdfPickerDialog.pick = staticmethod(
            lambda *_, **__: str(path)
        )
        edit_page.PdfPageSelectDialog.pick = staticmethod(
            lambda *_, **__: ([1], 1)
        )
        app.workspace.insert_requested.emit()
        app.settle()

    plain = write_document(app.folder / "düz.pdf", text_page("Metin"))
    signed = _signed(app.folder)
    before = signed.read_bytes()
    app.open(plain)
    insert(plain)
    assert app.workspace.notice.text == ""
    assert _save_warnings(app) == []

    for _ in range(2):
        insert(signed)
        assert app.workspace.notice.text == tr("tool.signature.embedded")
        assert _save_warnings(app) == [tr("tool.signature.embedded")]

    assert app.state.page_count == 4
    assert signed.read_bytes() == before

    turkish = tr("tool.signature.embedded")
    get_language_manager().set_language("en")
    assert _save_warnings(app) == [tr("tool.signature.embedded")]
    assert tr("tool.signature.embedded") != turkish

    # Başka belgede uyarı kalmaz.
    app.answer_leaving("discard")
    app.open(plain)
    assert _save_warnings(app) == []

    # Eklenemeyen belgenin imzası için uyarılmaz.
    def choose_and_lose(*_, **__):
        signed.unlink()

        return [1], 1

    edit_page.PdfPickerDialog.pick = staticmethod(lambda *_, **__: str(signed))
    edit_page.PdfPageSelectDialog.pick = staticmethod(choose_and_lose)
    app.workspace.insert_requested.emit()
    app.settle()
    assert app.state.page_count == 1
    assert _save_warnings(app) == []
    assert app.workspace.notice.text != tr("tool.signature.embedded")


def test_closing_from_another_screen_shows_the_save_box(tmp_path):
    run_in_app(close_from_another_screen, tmp_path)


def close_from_another_screen(app):
    app.open(write_document(app.folder / "düz.pdf", text_page("Metin")))
    app.workspace.rotate(90)
    app.settle()
    app.window.show_page("dashboard")
    asked = app.answer_leaving("save")

    app.window.close()
    app.pause()
    popover = app.workspace.popover
    assert len(asked) == 1
    assert app.window.isVisible() and popover.isVisible()

    popover._folder = app.folder
    popover._other.setChecked(True)
    popover.name.setText("çıktı")
    popover._submit()
    app.wait(lambda: not app.window.isVisible(), "pencerenin kapanması")

    with pikepdf.open(app.folder / "çıktı.pdf") as pdf:
        assert pdf.pages[0].Rotate == 90


def test_a_change_made_while_saving_keeps_the_document_open(tmp_path):
    run_in_app(change_while_saving, tmp_path)


def change_while_saving(app):
    app.open(write_document(app.folder / "düz.pdf", text_page("Metin")))
    app.workspace.rotate(90)
    app.settle()
    left = []

    def save(name):
        popover = app.workspace.popover
        app.workspace.save_then(lambda: left.append(True))
        popover._folder = app.folder
        popover._other.setChecked(True)
        popover.name.setText(name)
        popover._submit()

    save("ilk")
    app.workspace.rotate(90)
    app.settle()
    assert left == []
    assert app.workspace.has_unsaved_changes

    save("son")
    app.settle()
    assert left == [True]


def test_suggested_name_follows_the_language_until_it_is_typed(tmp_path):
    run_in_app(suggest_names, tmp_path)


def suggest_names(app):
    from pdf_reme.presentation.i18n import get_language_manager

    def suggested():
        app.key(Qt.Key.Key_S, CTRL)
        app.wait(popover.isVisible, "kaydetme kutusu")
        name = popover.name.text()
        app.key(Qt.Key.Key_Escape)
        assert not popover.isVisible()

        return name

    app.open(write_document(app.folder / "rapor.pdf", text_page("Metin")))
    app.workspace.rotate(90)
    app.settle()
    popover = app.workspace.popover

    assert suggested() == "rapor_düzenlendi"
    app.workspace.notice.show_text("Haber")
    get_language_manager().set_language("en")
    app.pause()
    assert not app.workspace.notice.text
    assert suggested() == "rapor_edited"

    app.key(Qt.Key.Key_S, CTRL)
    popover.name.setText("benim")
    get_language_manager().set_language("tr")
    app.pause()
    assert popover.name.text() == "benim"
    app.key(Qt.Key.Key_Escape)
    app.answer_leaving("discard")


def test_changes_are_kept_dropped_or_saved_before_leaving(tmp_path):
    run_in_app(leave_with_changes, tmp_path)


def leave_with_changes(app):
    source = write_document(app.folder / "ilk.pdf", text_page("İlk belge"))
    second = write_document(app.folder / "iki.pdf", *[text_page("İki")] * 2)
    app.open(source)
    app.workspace.duplicate()
    app.settle()
    first = app.workspace

    # İptal: hiçbir şey değişmez; pencere de kapanmaz.
    asked = app.answer_leaving("cancel")
    app.open(second)
    app.window.close()
    app.pause()
    assert len(asked) == 2
    assert app.window.isVisible()
    assert app.workspace is first and first.has_unsaved_changes

    # Başka ekrana geçmek belgeyi kapatmaz, soru da sormaz.
    app.window.show_page("merge")
    app.window.show_page("edit")
    assert len(asked) == 2 and app.workspace is first

    # Kaydet: kutu açılır; kayıt bitince yeni belge gelir.
    app.answer_leaving("save")
    app.page.add_files([str(second)])
    app.wait(first.popover.isVisible, "kaydetme kutusu")
    first.popover.name.setText("kayıt")
    first.popover._folder = app.folder
    first.popover._other.setChecked(True)
    first.popover._submit()
    app.wait(lambda: app.workspace is not first, "ikinci belge")
    app.settle()
    assert app.state.page_count == 2

    with pikepdf.open(app.folder / "kayıt.pdf") as pdf:
        assert len(pdf.pages) == 2

    # Bırak: değişiklik kaydedilmeden pencere kapanır.
    app.workspace.duplicate()
    app.settle()
    assert app.workspace.has_unsaved_changes
    app.answer_leaving("discard")
    app.close()

    with pikepdf.open(second) as pdf:
        assert len(pdf.pages) == 2


def test_closing_the_window_waits_for_the_running_job(tmp_path):
    run_in_app(close_with_a_running_job, tmp_path)


def close_with_a_running_job(app):
    release = threading.Event()
    finished, reported = [], []

    def job(session, check_cancelled):
        release.wait(20)
        finished.append(session.page_count)

    app.open(write_document(app.folder / "a.pdf", text_page("Metin")))
    app.workspace._submit_change(
        job, reported.append, reported.append, "edit.status.saving"
    )
    app.pause()
    threading.Timer(0.3, release.set).start()
    app.close()
    app.pause()
    assert finished == [1] and reported == []
