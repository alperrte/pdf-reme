"""Belgenin bütün sayfalarının okunabildiğini kanıtlayan sayfa sayısı."""

from pathlib import Path

import pikepdf
from pypdf import PdfReader

from pdf_reme.application.compression.errors import CompressionErrorReason
from pdf_reme.infrastructure.pdf.pdf_source import source_rejected


def complete_page_count(reader: PdfReader, pdf: pikepdf.Pdf) -> int:
    """Her okuyucu hasarlı sayfa ağacında göremediği sayfaları sessizce
    atlar; qpdf belgenin bildirdiği sayıyı da buna göre değiştirir. İki
    okuyucu ve belge aynı sayıyı vermezse kaynak reddedilir."""
    page_count = len(reader.pages)
    page_tree = reader.root_object["/Pages"]

    if (
        page_count == 0
        or "/Count" not in page_tree
        or page_tree["/Count"] != page_count
        or len(pdf.pages) != page_count
    ):
        raise source_rejected(CompressionErrorReason.SOURCE_CORRUPT)

    return page_count


def read_page_count(source: Path, reader: PdfReader) -> int:
    with pikepdf.open(source) as pdf:
        return complete_page_count(reader, pdf)
