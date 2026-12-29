"""Bağımsız incelemede bulunan yanlış başarılar: görünmeyen içerik, sözü
doğrulanamayan font ve belgenin başka yerinde sessiz değişiklik."""

import time
import zipfile
from xml.etree import ElementTree

import pikepdf
import pytest
import run_poc
from editing_poc import fixtures
from editing_poc.checks import (
    ImageChange,
    OutputMismatch,
    check_image_edit,
    check_text_edit,
)
from editing_poc.content import MAX_CONTENT_BYTES
from editing_poc.docx_export import export_docx
from editing_poc.editing import (
    EditRefused,
    replace_image,
    replace_text,
    save_edited,
)
from editing_poc.engines import qt_text
from editing_poc.layout import TableCandidate, find_text, page_items
from editing_poc.reader import Reason, read_page
from editing_poc.workflow import edit_image, edit_text
from pikepdf import Array, Dictionary, Name

A_LONG_TIME = 10


@pytest.fixture
def output(tmp_path):
    return tmp_path / "output.pdf"


def page_file(tmp_path, content, prepare=None, **resources):
    """`prepare(pdf)` ek kaynakları verir."""

    def document(pdf):
        fixtures.add_page(
            pdf,
            content,
            **{
                "Font": Dictionary(F1=fixtures.core_font()),
                **resources,
                **(prepare(pdf) if prepare else {}),
            },
        )

    return fixtures.build(tmp_path / "source.pdf", document)


def black_image(pdf):
    return fixtures.checker_image(pdf, (0, 0, 0))


def with_image(pdf):
    return {"XObject": Dictionary(Im1=black_image(pdf))}


# Üçgen kırpma: çevreleyen kutusu 0-200 x 600-800.
TRIANGLE = b"q 0 600 m 200 600 l 0 800 l h W n "


@pytest.mark.parametrize(
    ("content", "old", "new"),
    [
        (TRIANGLE + b"BT /F1 24 Tf 20 700 Td (Hi) Tj ET Q", "Hi", "Hi HELLO WOR"),
        (
            b"BT /F1 24 Tf 72 700 Td (Hi) Tj ET 1 g 110 690 400 40 re f",
            "Hi",
            "Hi SECRET VALUE",
        ),
        (
            b"BT /F1 24 Tf 300 700 Td [(aa) -300 (TOTAL 999)] TJ ET",
            "aa",
            "much longer replacement",
        ),
    ],
    ids=["triangle_clip", "covered", "tail_leaves_the_page"],
)
def test_text_that_cannot_be_seen_is_not_published(
    tmp_path, output, content, old, new
):
    source = page_file(tmp_path, content)

    with pytest.raises(OutputMismatch, match="görün"):
        edit_text(source, output, 0, old, new)

    assert not output.exists()


@pytest.mark.parametrize(
    "resources",
    [
        {"ExtGState": Dictionary(G0=Dictionary(ca=0))},
        {"ExtGState": Dictionary(G0=Dictionary(ca=1))},
    ],
    ids=["transparent", "opaque"],
)
def test_transparent_text_is_not_edited(tmp_path, output, resources):
    source = page_file(
        tmp_path, b"/G0 gs BT /F1 24 Tf 72 700 Td (Hello) Tj ET", **resources
    )

    if resources["ExtGState"].G0.ca:
        edit_text(source, output, 0, "Hello", "World")
        assert "World" in qt_text(output, 0)
        return

    with pytest.raises(OutputMismatch, match="eski içerik görünmüyor"):
        edit_text(source, output, 0, "Hello", "World")


def layered(tmp_path, content):
    """L1 katmanı kapalı, L2 açık."""

    def document(pdf):
        off, on = (
            pdf.make_indirect(Dictionary(Type=Name.OCG, Name=pikepdf.String(name)))
            for name in ("kapali", "acik")
        )
        image = black_image(pdf)
        image.OC = off
        fixtures.add_page(
            pdf,
            content,
            Font=Dictionary(F1=fixtures.core_font()),
            Properties=Dictionary(L1=off, L2=on),
            XObject=Dictionary(Im1=image),
        )
        pdf.Root.OCProperties = Dictionary(
            OCGs=Array([off, on]), D=Dictionary(OFF=Array([off]))
        )

    return fixtures.build(tmp_path / "source.pdf", document)


def test_text_in_a_hidden_layer_is_not_edited(tmp_path, output):
    source = layered(
        tmp_path,
        b"/OC /L1 BDC BT /F1 24 Tf 72 750 Td (Fiyat 100) Tj ET EMC "
        b"/OC /L2 BDC BT /F1 24 Tf 72 500 Td (Fiyat 100) Tj ET EMC",
    )

    with pytest.raises(OutputMismatch, match="eski içerik görünmüyor"):
        edit_text(source, output, 0, "100", "999", at=(150, 755))

    # Ekranda tek "100" var; görünmeyen, sayılan sırayı kaydırır.
    with pytest.raises(EditRefused, match="ambiguous_selection"):
        edit_text(source, output, 0, "100", "999", occurrence=1)

    assert not output.exists()
    edit_text(source, output, 0, "100", "999", at=(150, 505))


def test_image_in_a_hidden_layer_is_not_edited(tmp_path, output):
    source = layered(tmp_path, b"q 100 0 0 100 100 500 cm /Im1 Do Q")

    with pytest.raises(OutputMismatch, match="eski içerik görünmüyor"):
        edit_image(source, output, 0, 0)

    assert not output.exists()


def test_image_moved_behind_another_drawing_is_not_published(tmp_path, output):
    source = page_file(
        tmp_path,
        b"q 50 0 0 50 100 500 cm /Im1 Do Q 1 0 0 rg 300 400 200 200 re f",
        with_image,
    )

    with pytest.raises(OutputMismatch, match="yeni içerik görünmüyor"):
        edit_image(source, output, 0, 0, move=(1, 0, 0, 1, 250, 0))

    assert not output.exists()


def test_uncompressed_images_can_be_edited(tmp_path, output):
    def raw_image(pdf):
        image = black_image(pdf)

        return pdf.make_stream(
            image.read_bytes(),
            {
                key: value
                for key, value in image.stream_dict.items()
                if key not in ("/Filter", "/DecodeParms", "/Length")
            },
        )

    def document(pdf):
        fixtures.add_page(
            pdf,
            b"q 100 0 0 100 100 500 cm /Im1 Do Q",
            XObject=Dictionary(Im1=raw_image(pdf)),
        )

    source = fixtures.build(
        tmp_path / "source.pdf", document, compress_streams=False
    )

    with pikepdf.open(source) as pdf:
        assert "/Filter" not in pdf.pages[0].Resources.XObject.Im1

    edit_image(source, output, 0, 0, move=(1, 0, 0, 1, 50, 0))
    edit_image(source, tmp_path / "replaced.pdf", 0, 0, image=raw_image)


def lying_font(pdf):
    """Alt küme font; ToUnicode 1 ile 4'ün yerini değiştirmiş."""
    font = fixtures.EmbeddedFont(pdf, "AB 1234")
    one, four = (font.hex(text)[1:-1] for text in "14")
    table = font.object.ToUnicode.read_bytes()
    swapped = table.replace(b"<%s> <0031>" % one, b"<%s> <0034*>" % one)
    swapped = swapped.replace(b"<%s> <0034>" % four, b"<%s> <0031>" % four)
    assert swapped != table
    font.object.ToUnicode = pdf.make_stream(swapped.replace(b"*", b""))

    return font


def test_unproven_letters_are_not_written_with_the_original_font(
    tmp_path, output
):
    """Özgün fontla yazılan 11, sayfada 44 görünürdü."""

    def document(pdf):
        font = lying_font(pdf)
        fixtures.add_page(
            pdf,
            b"BT /F1 24 Tf 72 700 Td %s Tj ET" % font.hex("AB 1234"),
            Font=Dictionary(F1=font.object),
        )

    source = fixtures.build(tmp_path / "source.pdf", document)

    assert edit_text(source, output, 0, "AB", "11").substitute_fonts


def form(pdf, content):
    return pdf.make_stream(
        content,
        Type=Name.XObject,
        Subtype=Name.Form,
        BBox=Array([0, 0, 595, 842]),
        Resources=Dictionary(Font=Dictionary(F1=fixtures.core_font())),
    )


def two_pages(pdf):
    text = b"BT /F1 24 Tf 60 700 Td (Ali) Tj ET q 90 0 0 90 60 500 cm /Im1 Do Q"
    fixtures.add_page(
        pdf,
        text,
        Font=Dictionary(F1=fixtures.core_font()),
        XObject=Dictionary(Im1=black_image(pdf)),
    )
    fixtures.add_page(
        pdf,
        b"/Fm1 Do",
        XObject=Dictionary(Fm1=form(pdf, b"BT /F1 9 Tf 60 700 Td (100) Tj ET")),
    )


def change_form_on_another_page(pdf):
    pdf.pages[1].Resources.XObject.Fm1.write(
        b"BT /F1 9 Tf 60 700 Td (900) Tj ET"
    )


def change_decoding_of_the_image(pdf):
    image = pdf.pages[0].Resources.XObject.Im1
    image.DecodeParms = Dictionary(Predictor=2, Columns=3, Colors=3)


def change_the_document_language(pdf):
    pdf.Root.Lang = pikepdf.String("en")


def add_an_open_action(pdf):
    pdf.Root.OpenAction = Dictionary(S=Name.JavaScript, JS=pikepdf.String("1"))


@pytest.mark.parametrize(
    "corrupt",
    [
        change_form_on_another_page,
        change_decoding_of_the_image,
        change_the_document_language,
        add_an_open_action,
    ],
)
def test_silent_change_elsewhere_is_not_published(tmp_path, output, corrupt):
    source = fixtures.build(tmp_path / "source.pdf", two_pages)
    current = {}

    def change(pdf):
        content = read_page(pdf, 0)
        selection = find_text(content.glyphs, "Ali")[0]
        current.update(before=content, selection=selection)
        replace_text(pdf, content, selection, "Can")
        corrupt(pdf)

    with pytest.raises(OutputMismatch):
        save_edited(
            source,
            output,
            change,
            lambda candidate: check_text_edit(
                source, candidate, 0, **current, text="Can"
            ),
        )

    assert not output.exists()


def test_mask_added_to_the_new_image_is_noticed(tmp_path, output):
    source = fixtures.build(tmp_path / "source.pdf", two_pages)
    current = {}

    def change(pdf):
        content = read_page(pdf, 0)
        chosen, image = content.images[0], fixtures.checker_image(pdf, (9, 9, 99))

        with pikepdf.new() as alone:
            alone.Root.Image = alone.copy_foreign(image)
            alone.save(tmp_path / "intended.pdf")

        intended = (tmp_path / "intended.pdf").read_bytes()
        replace_image(pdf, content, chosen, image)
        image.SMask = pdf.make_stream(
            b"\x80",
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=1,
            Height=1,
            ColorSpace=Name.DeviceGray,
            BitsPerComponent=8,
        )
        current.update(
            before=content, change=ImageChange(chosen, chosen.quad, intended)
        )

    with pytest.raises(OutputMismatch, match="görsel"):
        save_edited(
            source,
            output,
            change,
            lambda candidate: check_image_edit(source, candidate, 0, **current),
        )


def test_total_size_of_the_forms_is_limited(tmp_path):
    """Küçük dosya, her biri sınırın altında kalan büyük formlarla."""
    count = 4

    def document(pdf):
        size = MAX_CONTENT_BYTES // (count - 1)
        fixtures.add_page(
            pdf,
            b" ".join(b"/Fm%d Do" % index for index in range(count)),
            XObject=Dictionary(
                {f"/Fm{index}": form(pdf, b" " * size) for index in range(count)}
            ),
        )

    with pikepdf.open(
        fixtures.build(tmp_path / "source.pdf", document)
    ) as pdf:
        assert read_page(pdf, 0).problems == {Reason.LIMIT_EXCEEDED}


def test_one_letter_on_a_long_page_is_checked_quickly(tmp_path, output):
    lines = b" ".join(
        b"1 0 0 1 20 %d Tm (%s) Tj" % (20 + 8 * index, b"abcde " * 14)
        for index in range(95)
    )
    source = page_file(tmp_path, b"BT /F1 6 Tf " + lines + b" ET")
    started = time.perf_counter()
    edit_text(source, output, 0, "c", "X", occurrence=400)

    assert time.perf_counter() - started < A_LONG_TIME


def test_hyphen_at_the_end_of_a_line(tmp_path, output):
    source = page_file(
        tmp_path,
        b"BT /F1 12 Tf 72 700 Td (this is an exam-) Tj 0 -14 Td (ple text) Tj ET",
    )
    edit_text(source, output, 0, "exam-", "test-")

    with pikepdf.open(output) as pdf:
        assert find_text(read_page(pdf, 0).glyphs, "test-")


def test_font_with_unreadable_flags(tmp_path, output):
    def document(pdf):
        font = fixtures.EmbeddedFont(pdf, "Alper")
        font.object.DescendantFonts[0].FontDescriptor.Flags = Name.Bad
        fixtures.add_page(
            pdf,
            b"BT /F1 24 Tf 72 700 Td %s Tj ET" % font.hex("Alper"),
            Font=Dictionary(F1=font.object),
        )

    source = fixtures.build(tmp_path / "source.pdf", document)
    edit_text(source, output, 0, "Alper", "Zeki")


@pytest.mark.parametrize(
    "content",
    [
        b"BT/F1 24 Tf 72 700 Td[(Hello)-300(all)]TJ 0 -40 Td[(End)]TJ ET",
        b"BT/F1 24 Tf 30 TL 72 700 Td(Hello)'(End)Tj ET",
    ],
    ids=["array", "next_line"],
)
def test_text_without_spaces_between_operators(tmp_path, output, content):
    edit_text(page_file(tmp_path, content), output, 0, "Hello", "Hallo")

    assert "Hallo" in qt_text(output, 0) and "End" in qt_text(output, 0)


def test_image_without_spaces_between_operators(tmp_path, output):
    source = page_file(
        tmp_path, b"q 50 0 0 50 100 500 cm/Im1 Do Q", with_image
    )
    edit_image(source, output, 0, 0, move=(1, 0, 0, 1, 250, 0))

    with pikepdf.open(output) as pdf:
        assert read_page(pdf, 0).images[0].quad[0] == (350, 500)


def test_word_file_does_not_replace_an_existing_one(tmp_path):
    target = tmp_path / "belge.docx"
    target.write_bytes(b"baska bir belge")

    with pytest.raises(FileExistsError):
        export_docx(target, [])

    assert target.read_bytes() == b"baska bir belge"


def test_word_file_contains_the_text_and_the_table(tmp_path):
    source = page_file(tmp_path, b"BT /F1 20 Tf 60 700 Td (a <b> & c) Tj ET")
    cells = (("Ad", "<&>"), ("Kalem", "12"))
    table = TableCandidate((0, 1, 2), (2, 1, 0), cells)

    with pikepdf.open(source) as pdf:
        content = read_page(pdf, 0)
        blocks = page_items(content.lines, content.glyphs)

    target = tmp_path / "belge.docx"
    export_docx(target, [[*blocks, table]])

    with zipfile.ZipFile(target) as archive:
        document = ElementTree.fromstring(archive.read("word/document.xml"))

    word = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    body = document[0]
    assert "".join(body[0].itertext()) == "a <b> & c"
    assert tuple(
        tuple("".join(cell.itertext()) for cell in row.iter(f"{word}tc"))
        for row in body.iter(f"{word}tr")
    ) == cells


@pytest.mark.parametrize("name", ["..", "POC-99", "C:/klasor"])
def test_unknown_experiment_never_starts(monkeypatch, name):
    """Deney, adını taşıyan klasörü silerek başlar."""
    monkeypatch.setattr(
        run_poc, "ProcessPoolExecutor", lambda _: pytest.fail("deney başladı")
    )

    assert run_poc.main(["POC-01", name]) == 2
