"""Belgenin açılması, bırakılması ve kapatılması."""

import threading
from pathlib import Path

import pikepdf
from editing_samples import text_page, write_document
from editor_app import CTRL, run_in_app
from PySide6.QtCore import Qt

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
    signed = app.folder / "imzalı.pdf"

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
        pdf.save(signed)

    for path, expected in (
        (plain, ""),
        (signed, tr("tool.signature.embedded")),
        (beside, tr("tool.signature.detached", name="ayrık.pdf.p7s")),
    ):
        app.open(path)
        assert app.workspace.notice.text == expected, path.name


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
