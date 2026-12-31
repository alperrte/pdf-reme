"""Araç hataları, belge adı açığa çıkmadan kayda geçer."""

import logging

import pytest

from pdf_reme.presentation import backend_gateway as gw

SECRET_NAME = "gizli-sozlesme.pdf"


def _fail(*_args, **_kwargs):
    raise RuntimeError(f"{SECRET_NAME} işlenemedi")


@pytest.mark.parametrize(
    "action",
    [
        lambda: gw.merge_pdfs([SECRET_NAME, SECRET_NAME], "birlesik"),
        lambda: gw.split_pdf(gw.SplitRequest(SECRET_NAME, "pages", "secim", expression="1")),
        lambda: gw.encrypt_pdf(SECRET_NAME, "kilitli", "parola"),
    ],
    ids=["merge", "split", "encrypt"],
)
def test_tool_failure_is_logged_without_the_document_name(action, monkeypatch, caplog) -> None:
    monkeypatch.setattr(gw, "read_pdf_page_count", lambda _path: 1)
    monkeypatch.setattr(gw, "_adding_documents", _fail)

    with caplog.at_level(logging.ERROR), pytest.raises(gw.OperationError) as failure:
        action()

    assert failure.value.reason == "conversion_failed"
    assert "code=conversion_failed type=RuntimeError" in caplog.text
    assert SECRET_NAME not in caplog.records[-1].getMessage()


def test_edit_failure_is_logged_without_the_document_name(caplog) -> None:
    with caplog.at_level(logging.ERROR):
        reason = gw.error_reason(RuntimeError(f"{SECRET_NAME} işlenemedi"))

    assert reason == "conversion_failed"
    assert "code=conversion_failed type=RuntimeError" in caplog.text
    assert SECRET_NAME not in caplog.records[-1].getMessage()


def test_failed_import_is_logged(tmp_path, monkeypatch, caplog) -> None:
    source = tmp_path / SECRET_NAME
    source.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(gw, "_precheck_failure", lambda _path: None)
    monkeypatch.setattr(gw.ImportDocumentService, "import_document", _fail)

    with caplog.at_level(logging.ERROR):
        (outcome,) = gw.import_documents([str(source)])

    assert (outcome.status, outcome.reason) == ("failed", "save_failed")
    assert "code=save_failed type=RuntimeError" in caplog.text
    assert SECRET_NAME not in caplog.records[-1].getMessage()
