"""Sayfa işlemlerinin kaynak ve hedef denetimleri."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pikepdf
from pikepdf import Pdf
from pypdf import PdfReader

from pdf_reme.infrastructure.pdf.page_count import complete_page_count
from pdf_reme.infrastructure.pdf.pdf_source import rejecting_unreadable


def require_pdf_file(path: Path, missing: str, wrong_type: str) -> None:
    if not path.exists():
        raise FileNotFoundError(f"{missing}: {path}")

    if not path.is_file():
        raise ValueError(f"PDF kaynağı bir dosya olmalıdır: {path}")

    if path.suffix.lower() != ".pdf":
        raise ValueError(f"{wrong_type}: {path}")


def require_different_file(source: Path, target: Path, message: str) -> None:
    if source.resolve() == target.resolve():
        raise ValueError(message)


def require_page(number: int, pdf: Pdf, message: str) -> None:
    if not 1 <= number <= len(pdf.pages):
        raise ValueError(f"{message}: {number}")


@contextmanager
def open_unencrypted(path: Path, encrypted_message: str) -> Iterator[Pdf]:
    """Parola sormadan açılan şifreli PDF'ler de reddedilir: çıktı şifresiz
    olacağı için koruma sessizce kalkardı. Sayfaları eksik okunan belge de
    reddedilir."""
    try:
        pdf = pikepdf.open(path)
    except pikepdf.PasswordError as error:
        raise ValueError(encrypted_message) from error

    with pdf:
        if pdf.is_encrypted:
            raise ValueError(encrypted_message)

        with rejecting_unreadable():
            complete_page_count(PdfReader(path), pdf)

        yield pdf
