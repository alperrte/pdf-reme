"""Denetim, yazan koddan bağımsızdır: elle bozulmuş çıktı kabul edilmemeli."""

import pytest
from pikepdf import Array, Dictionary, Name

from pdf_reme.application.editing.refusal import (
    EditRefusalReason as Reason,
)
from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.infrastructure.pdf.content.page_content_reader import (
    read_page_content,
)
from pdf_reme.infrastructure.pdf.editing.edit_check import check_text_edit
from pdf_reme.infrastructure.pdf.opened_document import OpenedDocument
from tests.integration.editing_samples import (
    add_page,
    core_font,
    make_form,
    write_document,
)

FIRST = b"BT /F1 14 Tf 1 0 0 1 60 700 Tm (Before) Tj ET\n"
CHOSEN = b"BT /F1 14 Tf 1 0 0 1 60 650 Tm (Target) Tj ET\n"
LAST = b"BT /F1 14 Tf 1 0 0 1 60 600 Tm (Behind) Tj ET\n"
FORM = b"0.5 g 300 300 100 100 re f"
ORIGINAL = FIRST + CHOSEN + LAST + b"/X1 Do\n"


def write(path, content, *, form=FORM, font="Helvetica", change=None):
    def build(pdf):
        page = add_page(
            pdf,
            content,
            xobjects={"X1": make_form(pdf, form)},
            F1=core_font(font),
        )

        if change:
            change(pdf, page)

    return write_document(path, build)


def refusal(tmp_path, content, text="Result", **options):
    """`Target` yerine `text` yazıldığı söylenen çıktının ret nedeni."""
    before, after = tmp_path / "before.pdf", tmp_path / "after.pdf"
    write(before, ORIGINAL)
    write(after, content, **options)

    with OpenedDocument.open(
        before, allow_encrypted=False, allow_signed=False
    ) as document:
        glyphs = read_page_content(document, document.page_reference(0)).glyphs

    selected = glyphs[len("Before") : len("BeforeTarget")]

    try:
        check_text_edit(
            before, after, selected, text, check_cancelled=lambda: None
        )
    except EditRefusedError as error:
        (reason,) = error.reasons
        return reason

    return None


def replaced(new, content=ORIGINAL):
    return content.replace(b"(Target) Tj", new)


def test_correct_replacement_and_deletion_are_accepted(tmp_path):
    assert refusal(tmp_path, replaced(b" [(Result)] TJ ")) is None
    assert refusal(tmp_path, replaced(b" [] TJ "), "") is None


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        # Başka bir metin yazılmış veya hiç yazılmamış.
        (replaced(b" [(Resalt)] TJ "), Reason.TEXT_MISMATCH),
        (ORIGINAL, Reason.UNSELECTED_CONTENT_CHANGED),
        (replaced(b" [(Result) 9000 (Target)] TJ "), Reason.TEXT_MISMATCH),
        (replaced(b" [-400 (Result)] TJ "), Reason.TEXT_MISMATCH),
        (replaced(b" [(Res) -200 (ult)] TJ "), Reason.TEXT_MISMATCH),
        # Yanlış kelime değişmiş.
        (
            ORIGINAL.replace(b"Before", b"Result"),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        (
            replaced(b" [(Result)] TJ ").replace(b"Behind", b"Beside"),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        # Seçilmeyen metin kaymış veya silinmiş.
        (
            replaced(b" [(Result)] TJ ").replace(b"60 600", b"61 600"),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        (
            replaced(b" [(Result)] TJ ").replace(LAST, b""),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        # Eski metin de duruyor.
        (
            replaced(b" [(Result)] TJ 1 0 0 1 60 650 Tm (Target) Tj "),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        # Beyaz kutuyla örtme.
        (
            replaced(b" [(Result)] TJ ") + b"1 g 60 645 60 20 re f",
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        # Yeni metin görünmez, kaymış veya başka boyda.
        (
            replaced(b" 3 Tr [(Result)] TJ 0 Tr "),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        (
            replaced(b" 5 0 Td [(Result)] TJ "),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        (
            replaced(b" /F1 9 Tf [(Result)] TJ "),
            Reason.TEXT_MISMATCH,
        ),
        (replaced(b" (Result"), Reason.UNSELECTED_CONTENT_CHANGED),
    ],
)
def test_tampered_content_is_refused(tmp_path, content, expected):
    assert refusal(tmp_path, content) is expected


def set_crop(pdf, page):
    page.CropBox = Array([0, 0, 500, 700])


def add_link(pdf, page):
    page.Annots = Array(
        [
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Square,
                Rect=Array([55, 640, 200, 670]),
                C=Array([1, 0, 0]),
            )
        ]
    )


@pytest.mark.parametrize(
    "options",
    [
        {"form": b"0.6 g 300 300 100 100 re f"},
        {"font": "Times-Roman"},
        {"change": set_crop},
        {"change": add_link},
    ],
    ids=["form", "font", "page box", "annotation"],
)
def test_changed_surroundings_are_refused(tmp_path, options):
    assert refusal(tmp_path, replaced(b" [(Result)] TJ "), **options) is not None


def test_unreadable_output_is_refused(tmp_path):
    before, after = tmp_path / "before.pdf", tmp_path / "after.pdf"
    write(before, ORIGINAL)
    after.write_bytes(before.read_bytes()[:400])

    with OpenedDocument.open(
        before, allow_encrypted=False, allow_signed=False
    ) as document:
        glyphs = read_page_content(document, document.page_reference(0)).glyphs

    with pytest.raises(EditRefusedError) as refused:
        check_text_edit(
            before, after, glyphs[6:12], "Result", check_cancelled=lambda: None
        )

    assert refused.value.reasons == {Reason.INVALID_OUTPUT}
