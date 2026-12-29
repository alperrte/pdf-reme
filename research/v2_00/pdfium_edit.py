"""PDFium'un kendi düzenleme API'siyle metin değiştirme; yalnızca karşılaştırma
içindir ve projenin ortamında çalışmaz. pypdfium2 5.16.1 kurulu ayrı bir
geçici ortam gerekir:

    <ortam>/python pdfium_edit.py kaynak.pdf çıktı.pdf "eski" "yeni"

`FPDFText_SetText` sonucu ile dosyaya gerçekten ne yazıldığı ayrı şeylerdir;
çıktı `pdfium_comparison.py` ile incelenir."""

import ctypes
import sys

import pypdfium2 as pdfium
from pypdfium2 import raw


def edit(source: str, output: str, old: str, new: str) -> bool:
    document = pdfium.PdfDocument(source)
    page = document[0]
    text_page = page.get_textpage()
    target = next(
        item
        for item in page.get_objects(filter=(raw.FPDF_PAGEOBJ_TEXT,))
        if _text(item, text_page) == old
    )
    data = ctypes.create_string_buffer(new.encode("utf-16-le") + b"\0\0")
    accepted = raw.FPDFText_SetText(
        target.raw, ctypes.cast(data, raw.FPDF_WIDESTRING)
    )
    generated = raw.FPDFPage_GenerateContent(page.raw)
    document.save(output)

    return bool(accepted and generated)


def _text(item: pdfium.PdfObject, text_page: pdfium.PdfTextPage) -> str:
    size = raw.FPDFTextObj_GetText(item.raw, text_page.raw, None, 0)
    data = ctypes.create_string_buffer(size)
    raw.FPDFTextObj_GetText(
        item.raw,
        text_page.raw,
        ctypes.cast(data, ctypes.POINTER(raw.FPDF_WCHAR)),
        size,
    )

    return data.raw.decode("utf-16-le").rstrip("\0")


if __name__ == "__main__":
    print(edit(*sys.argv[1:5]))
