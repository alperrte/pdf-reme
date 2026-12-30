"""Sayfa içeriği testlerinin ortak, sentetik belgeleri."""

import pikepdf
from pikepdf import Array, Dictionary, Name

from pdf_reme.infrastructure.pdf.content.page_content_reader import (
    read_page_content,
)
from pdf_reme.infrastructure.pdf.opened_document import OpenedDocument


def simple_font(*, width=500, ascent=800, descent=-200, **changes):
    """Her harfi aynı genişlikte: 10 puntoda ilerleme 5, üst sınır 8, alt
    sınır -2 olur; beklenen yerler elle hesaplanabilir."""
    return Dictionary(
        {
            "/Type": Name.Font,
            "/Subtype": Name.Type1,
            "/BaseFont": Name("/Sentetik"),
            "/Encoding": Name.WinAnsiEncoding,
            "/FirstChar": 0,
            "/Widths": Array([width] * 256),
            "/FontDescriptor": Dictionary(
                Type=Name.FontDescriptor,
                Flags=32,
                Ascent=ascent,
                Descent=descent,
            ),
            **changes,
        }
    )


def add_form(pdf, name, content, *, owner=None, **entries):
    """Formu `owner` sözlüğüne, verilmezse ilk sayfaya ekler."""
    form = pdf.make_stream(
        content,
        {
            "/Type": Name.XObject,
            "/Subtype": Name.Form,
            "/BBox": Array([0, 0, 1000, 1000]),
            **entries,
        },
    )
    resources = (pdf.pages[0].obj if owner is None else owner).Resources

    if "/XObject" not in resources:
        resources.XObject = Dictionary()

    resources.XObject[name] = form

    return form


def add_image(pdf, name):
    image = pdf.make_stream(
        b"\x00",
        {
            "/Type": Name.XObject,
            "/Subtype": Name.Image,
            "/Width": 1,
            "/Height": 1,
            "/BitsPerComponent": 8,
            "/ColorSpace": Name.DeviceGray,
        },
    )
    resources = pdf.pages[0].obj.Resources

    if "/XObject" not in resources:
        resources.XObject = Dictionary()

    resources.XObject[name] = image

    return image


def write_page(path, *streams, change=None):
    """`/F1` fontu olan tek sayfa. Birden çok akış `/Contents` dizisi
    olur."""
    with pikepdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(600, 800)).obj
        page.Resources = Dictionary(Font=Dictionary(F1=simple_font()))
        parts = [pdf.make_stream(stream) for stream in streams]
        page.Contents = parts[0] if len(parts) == 1 else Array(parts)

        if change is not None:
            change(pdf)

        pdf.save(path)

    return path


def open_document(path):
    return OpenedDocument.open(path, allow_encrypted=False, allow_signed=False)


def read_page(path, **options):
    with open_document(path) as document:
        return read_page_content(
            document, document.page_reference(0), **options
        )


def origins(content):
    return [
        (round(glyph.origin.x, 6), round(glyph.origin.y, 6))
        for glyph in content.glyphs
    ]


def texts(content):
    return "".join(glyph.text for glyph in content.glyphs)


def issue_counts(content):
    return {issue.kind: issue.count for issue in content.issues}
