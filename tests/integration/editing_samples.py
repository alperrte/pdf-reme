"""Düzenleme testlerinin ortak, sentetik belgeleri."""

import pikepdf
from pikepdf import Array, Dictionary, Name

from pdf_reme.application.editing.session import EditingSession
from pdf_reme.infrastructure.pdf.editing.pdf_document_editor import (
    PdfDocumentEditor,
)
from pdf_reme.infrastructure.pdf.fonts.embedding import (
    LIBERATION_SANS,
    FontStack,
    glyph_texts,
)

PAGE_SIZE = (595, 842)
TURKISH_LETTERS = (
    "abcçdefgğhıijklmnoöprsştuüvyzABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ 0123456789.,"
)


def core_font(name="Helvetica"):
    return Dictionary(
        Type=Name.Font,
        Subtype=Name.Type1,
        BaseFont=Name(f"/{name}"),
        Encoding=Name.WinAnsiEncoding,
    )


class EmbeddedFont:
    """Gerçek üreticilerin yazdığı gibi gömülmüş, yalnızca verilen harfleri
    taşıyan Type0 font."""

    def __init__(self, pdf, characters, *, bold=False):
        self._stack = FontStack(LIBERATION_SANS, bold)
        laid = self._stack.lay_out("".join(sorted(set(characters))))
        ((font, texts),) = glyph_texts(laid).items()
        self._codes = {text: glyph for glyph, text in texts.items()}
        self.object = pdf.make_indirect(font.embed(pdf, texts))

    def show(self, text):
        codes = "".join(f"{self._codes[letter]:04X}" for letter in text)

        return f"<{codes}> Tj".encode()


def add_page(pdf, *streams, xobjects=None, **fonts):
    page = pdf.add_blank_page(page_size=PAGE_SIZE).obj
    parts = [pdf.make_stream(stream) for stream in streams]
    page.Contents = parts[0] if len(parts) == 1 else Array(parts)
    page.Resources = Dictionary(
        Font=Dictionary({f"/{name}": font for name, font in fonts.items()})
    )

    if xobjects:
        page.Resources.XObject = Dictionary(
            {f"/{name}": item for name, item in xobjects.items()}
        )

    return page


def make_form(pdf, content, **entries):
    return pdf.make_stream(
        content,
        {
            "/Type": Name.XObject,
            "/Subtype": Name.Form,
            "/BBox": Array([0, 0, *PAGE_SIZE]),
            **{f"/{key}": value for key, value in entries.items()},
        },
    )


def write_document(path, *builders):
    with pikepdf.new() as pdf:
        for build in builders:
            build(pdf)

        pdf.save(path)

    return path


def text_page(*lines, size=14, rotation=0, leading=40):
    """Her satırı ayrı bir komutla yazılan sayfa."""

    def build(pdf):
        font = EmbeddedFont(pdf, TURKISH_LETTERS)
        shown = b"\n".join(
            b"BT /F1 %d Tf 1 0 0 1 60 %d Tm " % (size, 740 - leading * number)
            + font.show(line)
            + b" ET"
            for number, line in enumerate(lines)
        )
        add_page(pdf, shown, F1=font.object).Rotate = rotation

    return build


def open_session(path):
    return EditingSession(PdfDocumentEditor.open(path))


def edit_pages(source, target, edit):
    """edit(oturum, sayfa numaraları) sonucunu target olarak kaydeder."""
    with open_session(source) as session:
        edit(session, session.order)

        session.save_as(target)

    return target


def find(session, text, *, page=0, occurrence=0):
    return session.page(page).layout.find(text)[occurrence]


def page_text(session, page=0):
    return "\n".join(line.text for line in session.page(page).layout.lines)


def content_bytes(path):
    with pikepdf.open(path) as pdf:
        return [_streams(page.obj) for page in pdf.pages]


def _streams(page):
    contents = page.Contents
    parts = contents if isinstance(contents, Array) else [contents]

    return [part.read_bytes() for part in parts]
