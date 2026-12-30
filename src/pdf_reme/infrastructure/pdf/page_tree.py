"""Belgenin bütün sayfalarının okunabildiğinin denetimi."""

import pikepdf
from pypdf import PdfReader


def has_complete_pages(reader: PdfReader, pdf: pikepdf.Pdf) -> bool:
    """Her okuyucu hasarlı sayfa ağacında göremediği sayfaları sessizce
    atlar; qpdf belgenin bildirdiği sayıyı da buna göre değiştirir. İki
    okuyucu ve belge aynı sayıyı vermelidir."""
    page_count = len(reader.pages)
    page_tree = reader.root_object["/Pages"]

    return (
        page_count > 0
        and "/Count" in page_tree
        and page_tree["/Count"] == page_count
        and len(pdf.pages) == page_count
    )
