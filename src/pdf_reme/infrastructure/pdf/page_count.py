"""Bütün sayfaları okunabilen belgenin sayfa sayısı."""

from pathlib import Path

import pikepdf
from pypdf import PdfReader

from pdf_reme.application.compression.errors import CompressionErrorReason
from pdf_reme.infrastructure.pdf.page_tree import has_complete_pages
from pdf_reme.infrastructure.pdf.pdf_source import source_rejected


def complete_page_count(reader: PdfReader, pdf: pikepdf.Pdf) -> int:
    """Sayfaları eksik okunan kaynak reddedilir."""
    if not has_complete_pages(reader, pdf):
        raise source_rejected(CompressionErrorReason.SOURCE_CORRUPT)

    return len(pdf.pages)


def read_page_count(source: Path, reader: PdfReader) -> int:
    with pikepdf.open(source) as pdf:
        return complete_page_count(reader, pdf)
