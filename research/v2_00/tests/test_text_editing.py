import unicodedata

import pikepdf
import pytest
import uharfbuzz as hb
from editing_poc import fixtures
from editing_poc.checks import OutputMismatch, check_text_edit
from editing_poc.editing import EditRefused, replace_text, save_edited
from editing_poc.engines import pypdf_text, qt_text
from editing_poc.fixtures import ORIGINAL_TEXT, TITLE, TURKISH, build
from editing_poc.layout import find_text
from editing_poc.reader import read_page
from editing_poc.workflow import edit_text


def glyphs_of(path, page=0):
    with pikepdf.open(path) as pdf:
        return read_page(pdf, page).glyphs


def places(path, text):
    return [glyphs[0].quad[0] for glyphs in find_text(glyphs_of(path), text)]


def single_page(path, content):
    font = pikepdf.Dictionary(F1=fixtures.core_font())

    return build(path, lambda pdf: fixtures.add_page(pdf, content, Font=font))


@pytest.fixture
def source(tmp_path):
    return build(tmp_path / "source.pdf", fixtures.replacement_document)


@pytest.fixture
def output(tmp_path):
    return tmp_path / "output.pdf"


def test_only_the_show_instruction_changes(source, output):
    original = source.read_bytes()
    edit = edit_text(source, output, 0, TITLE, "PDF-REME Yeni Belge", 0)

    with pikepdf.open(source) as old, pikepdf.open(output) as new:
        before = old.pages[0].Contents.read_bytes()
        after = new.pages[0].Contents.read_bytes()

        assert old.pages[1].Contents.read_bytes() == new.pages[1].Contents.read_bytes()

    head, tail = before.split(b"(PDF-REME Test Belgesi) Tj", 1)

    assert after.startswith(head)
    assert after.endswith(tail)
    assert source.read_bytes() == original
    assert not edit.substitute_fonts
    assert b"Test Belgesi" not in after[: -len(tail)]


@pytest.mark.parametrize("occurrence", [0, 1])
def test_selected_occurrence_is_replaced(source, output, occurrence):
    before = places(source, TITLE)
    edit_text(source, output, 0, TITLE, "Baska", occurrence)

    assert places(output, "Baska") == [pytest.approx(before[occurrence])]
    assert places(output, TITLE) == [pytest.approx(before[1 - occurrence])]


@pytest.mark.parametrize("kind", ["core", "truetype", "subset", "serif"])
def test_turkish_text_is_readable_in_both_engines(tmp_path, output, kind):
    source = build(tmp_path / "source.pdf", fixtures.font_document(kind))
    edit = edit_text(source, output, 0, ORIGINAL_TEXT, TURKISH, 0)

    assert edit.substitute_fonts
    assert TURKISH in qt_text(output, 0)
    assert TURKISH in pypdf_text(output, 0)


@pytest.mark.parametrize(
    ("kind", "is_kept"), [("core", True), ("truetype", True), ("subset", False)]
)
def test_only_a_proven_font_is_kept(tmp_path, output, kind, is_kept):
    """Alt kümede harflerin ne çizdiğini yalnızca ToUnicode söyler."""
    source = build(tmp_path / "source.pdf", fixtures.font_document(kind))
    edit = edit_text(source, output, 0, ORIGINAL_TEXT, "eTslrap", 0)

    assert (not edit.substitute_fonts) == is_kept


def test_decomposed_input_is_written_composed(source, output):
    text = unicodedata.normalize("NFD", "Çığ Şüö")
    edit_text(source, output, 0, TITLE, text, 0)

    assert "Çığ Şüö" in qt_text(output, 0)


@pytest.mark.parametrize(
    ("text", "reason"),
    [("سلام", "complex_script"), ("🙂", "unsupported_character")],
)
def test_text_that_cannot_be_written_is_refused(source, output, text, reason):
    with pytest.raises(EditRefused) as error:
        edit_text(source, output, 0, TITLE, text, 0)

    assert error.value.reason == reason
    assert not output.exists()


def test_word_split_over_instructions_keeps_the_rest_in_place(tmp_path, output):
    # Gerçek belgelerde çıktı denetiminin yakaladığı hata.
    source = single_page(
        tmp_path / "source.pdf",
        b"BT /F1 20 Tf 60 700 Td (Al) Tj (per Test) Tj ET",
    )
    before = places(source, "Test")
    edit_text(source, output, 0, "Alper", "Bir")

    assert places(output, "Test") == [pytest.approx(before[0])]
    assert places(output, "Alper") == []


def test_text_can_be_deleted(source, output):
    edit_text(source, output, 0, TITLE, "", occurrence=1)

    assert len(places(output, TITLE)) == 1


def test_existing_output_is_not_overwritten(source, output):
    output.write_bytes(b"baska dosya")

    with pytest.raises(FileExistsError):
        edit_text(source, output, 0, TITLE, "Yeni", 0)

    assert output.read_bytes() == b"baska dosya"


def prepend(pdf, data):
    contents = pdf.pages[0].Contents
    contents.write(data + contents.read_bytes())


def append(pdf, data):
    contents = pdf.pages[0].Contents
    contents.write(contents.read_bytes() + data)


def cover_and_rewrite(pdf, content, selection):
    """Beyaz dikdörtgen üstüne yeni metin: yasak olan sahte düzenleme."""
    append(
        pdf,
        b"1 g 60 720 300 40 re f "
        b"BT /F1 24 Tf 0 g 60 730 Td (Yeni) Tj ET",
    )


def edit_other_occurrence(pdf, content, selection):
    replace_text(pdf, content, find_text(content.glyphs, TITLE)[1], "Yeni")


def also_move_the_page(pdf, content, selection):
    replace_text(pdf, content, selection, "Yeni")
    prepend(pdf, b"1 0 0 1 0 -5 cm ")


def also_edit_the_other_page(pdf, content, selection):
    replace_text(pdf, content, selection, "Yeni")
    pdf.pages[1].Contents.write(b"")


def write_other_text(pdf, content, selection):
    replace_text(pdf, content, selection, "Yemi")


def replace_and_patch(old, new):
    """Doğru değişiklikten sonra içerikte bir şey daha değiştirir."""

    def edit(pdf, content, selection):
        replace_text(pdf, content, selection, "Yeni")
        contents = pdf.pages[0].Contents
        data = contents.read_bytes()

        assert old in data
        contents.write(data.replace(old, new, 1))

    return edit


def also_swap_the_image(pdf, content, selection):
    replace_text(pdf, content, selection, "Yeni")
    pdf.pages[0].Resources.XObject.Im1 = fixtures.checker_image(
        pdf, (0, 200, 0)
    )


def also_draw_a_rectangle(pdf, content, selection):
    replace_text(pdf, content, selection, "Yeni")
    append(pdf, b" 1 g 60 300 200 200 re f")


@pytest.mark.parametrize(
    "wrong_edit",
    [
        cover_and_rewrite,
        edit_other_occurrence,
        also_move_the_page,
        also_edit_the_other_page,
        write_other_text,
        also_swap_the_image,
        also_draw_a_rectangle,
        # Görünmez, arka plan renginde ve başka yerde yeni metin.
        replace_and_patch(b"60 730 Td", b"3 Tr 60 730 Td"),
        replace_and_patch(b"0 0 0.6 rg", b"0.9 0.95 1 rg"),
        replace_and_patch(b"60 730 Td", b"260 230 Td"),
        # Seçilmeyen paragraf beyaza boyandı.
        replace_and_patch(b"BT 0 g ", b"BT 1 g "),
    ],
)
def test_wrong_output_is_never_published(source, output, wrong_edit):
    current = {}

    def change(pdf):
        content = read_page(pdf, 0)
        selection = find_text(content.glyphs, TITLE)[0]
        current.update(content=content, selection=selection)
        wrong_edit(pdf, content, selection)

    with pytest.raises(OutputMismatch):
        save_edited(
            source,
            output,
            change,
            lambda candidate: check_text_edit(
                source,
                candidate,
                0,
                current["content"],
                current["selection"],
                "Yeni",
            ),
        )

    assert not output.exists()


def test_wrong_code_in_to_unicode_is_not_used(tmp_path, output):
    """A çizen koda ToUnicode Z diyor; metin ekranda AAAA görünürdü."""
    lie = b"1 beginbfchar\n<41> <005A>\nendbfchar"

    def document(pdf):
        font = fixtures.core_font("Courier")
        font.ToUnicode = pdf.make_stream(lie)
        fixtures.add_page(
            pdf,
            b"BT /F1 24 Tf 60 700 Td (hello) Tj ET",
            Font=pikepdf.Dictionary(F1=font),
        )

    source = build(tmp_path / "source.pdf", document)
    edit_text(source, output, 0, "hello", "ZZZZ")

    with pikepdf.open(output) as pdf:
        assert b"<5a5a5a5a>" in pdf.pages[0].Contents.read_bytes()


def in_form(content, box):
    def document(pdf):
        form = pdf.make_stream(
            content,
            Type=pikepdf.Name.XObject,
            Subtype=pikepdf.Name.Form,
            BBox=pikepdf.Array(box),
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary(F1=fixtures.core_font())
            ),
        )
        fixtures.add_page(pdf, b"/Fm0 Do", XObject=pikepdf.Dictionary(Fm0=form))

    return document


def on_page(content):
    def document(pdf):
        fixtures.add_page(
            pdf, content, Font=pikepdf.Dictionary(F1=fixtures.core_font())
        )

    return document


@pytest.mark.parametrize(
    "document",
    [
        in_form(b"BT /F1 24 Tf 100 700 Td (Ali) Tj ET", [95, 690, 135, 725]),
        on_page(b"q 95 690 40 35 re W n BT /F1 24 Tf 100 700 Td (Ali) Tj ET Q"),
        on_page(b"BT /F1 24 Tf 540 700 Td (Ali) Tj ET"),
    ],
    ids=["form", "clip", "page"],
)
def test_text_outside_the_visible_area_is_not_published(
    tmp_path, output, document
):
    source = build(tmp_path / "source.pdf", document)

    with pytest.raises(OutputMismatch, match="görünen alan"):
        edit_text(source, output, 0, "Ali", "Ali Veli Mehmet")

    assert not output.exists()
    # Sığan metin aynı yerde yazılır.
    edit_text(source, output, 0, "Ali", "Ayl")


@pytest.mark.parametrize(
    ("content", "text", "reason"),
    [
        # Sağdaki harf önce çiziliyor.
        (b"BT /F1 24 Tf 300 700 Td [(B) 1400 (A)] TJ ET", "AB", "scattered_selection"),
        (b"BT /F1 24 Tf 0 0 0 0 100 700 Tm (Hi) Tj ET", "Hi", "singular_matrix"),
    ],
)
def test_unusual_placement_is_refused(tmp_path, output, content, text, reason):
    source = single_page(tmp_path / "source.pdf", content)

    with pytest.raises(EditRefused) as error:
        edit_text(source, output, 0, text, "XY")

    assert error.value.reason == reason


def test_next_column_in_the_same_instruction_stays(tmp_path, output):
    source = single_page(
        tmp_path / "source.pdf",
        b"BT /F1 12 Tf 60 700 Td [(Ali) -25000 (Total)] TJ ET",
    )
    before = places(source, "Total")
    edit_text(source, output, 0, "Ali", "Abdurrahman Gazi")

    assert places(output, "Total") == [pytest.approx(before[0])]


def test_actual_text_around_a_form_is_refused(tmp_path, output):
    def document(pdf):
        in_form(b"BT /F1 24 Tf 100 700 Td (Gizli) Tj ET", [0, 0, 595, 842])(pdf)
        contents = pdf.pages[0].Contents
        contents.write(b"/Span << /ActualText (Gizli) >> BDC /Fm0 Do EMC")

    source = build(tmp_path / "source.pdf", document)

    with pytest.raises(EditRefused) as error:
        edit_text(source, output, 0, "Gizli", "Yeni")

    assert error.value.reason == "actual_text"


@pytest.mark.parametrize(
    ("page", "occurrence", "reason"),
    [(9, 0, "page_not_found"), (0, -1, "empty_selection"), (0, 9, "empty_selection")],
)
def test_missing_target_is_refused(source, output, page, occurrence, reason):
    with pytest.raises(EditRefused) as error:
        edit_text(source, output, page, TITLE, "Yeni", occurrence)

    assert error.value.reason == reason


def whole_font(pdf, characters):
    """Tam dosyası gömülü, harfleri doğrulanabilen Type0 font."""
    data = (fixtures.FONTS / "LiberationSans-Regular.ttf").read_bytes()
    face = hb.Face(data)
    font = hb.Font(face)
    glyphs = {char: font.get_nominal_glyph(ord(char)) for char in characters}
    widths = pikepdf.Array()
    pairs = b""

    for char, glyph in glyphs.items():
        advance = font.get_glyph_h_advance(glyph) * 1000 / face.upem
        widths.extend([glyph, pikepdf.Array([round(advance)])])
        pairs += b"<%04X> <%04X> " % (glyph, ord(char))

    descendant = pikepdf.Dictionary(
        Type=pikepdf.Name.Font,
        Subtype=pikepdf.Name.CIDFontType2,
        BaseFont=pikepdf.Name.LiberationSans,
        CIDSystemInfo=pikepdf.Dictionary(
            Registry=pikepdf.String("Adobe"),
            Ordering=pikepdf.String("Identity"),
            Supplement=0,
        ),
        CIDToGIDMap=pikepdf.Name.Identity,
        W=widths,
        FontDescriptor=pikepdf.Dictionary(
            Type=pikepdf.Name.FontDescriptor,
            FontName=pikepdf.Name.LiberationSans,
            Flags=32,
            FontFile2=pdf.make_stream(data),
        ),
    )
    dictionary = pikepdf.Dictionary(
        Type=pikepdf.Name.Font,
        Subtype=pikepdf.Name.Type0,
        BaseFont=pikepdf.Name.LiberationSans,
        Encoding=pikepdf.Name("/Identity-H"),
        DescendantFonts=pikepdf.Array([pdf.make_indirect(descendant)]),
        ToUnicode=pdf.make_stream(
            b"%d beginbfchar %s endbfchar" % (len(glyphs), pairs)
        ),
    )

    return dictionary, lambda text: b"<%s>" % b"".join(
        b"%04X" % glyphs[char] for char in text
    )


@pytest.mark.parametrize("text", ["שלום", "אבא", "q\u0302x"])
def test_own_font_does_not_write_scripts_that_need_shaping(
    tmp_path, output, text
):
    """Font bu harfleri taşır; harfleri yan yana dizmek yazıyı bozar."""

    def document(pdf):
        font, shown = whole_font(pdf, dict.fromkeys("abc" + text))
        fixtures.add_page(
            pdf,
            b"BT /F1 24 Tf 72 700 Td %s Tj ET" % shown("abc"),
            Font=pikepdf.Dictionary(F1=font),
        )

    source = build(tmp_path / "source.pdf", document)

    with pytest.raises(EditRefused, match="complex_script"):
        edit_text(source, output, 0, "abc", text)

    assert not output.exists()
    assert not edit_text(source, output, 0, "abc", "cba").substitute_fonts


def test_unreadable_image_on_another_page_is_kept(tmp_path, output):
    def document(pdf):
        on_page(b"BT /F1 24 Tf 60 700 Td (Ali) Tj ET")(pdf)
        image = pdf.make_stream(
            b"x", Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image
        )
        fixtures.add_page(pdf, b"", XObject=pikepdf.Dictionary(Im1=image))

    source = build(tmp_path / "source.pdf", document)
    edit_text(source, output, 0, "Ali", "Can")

    with pikepdf.open(output) as pdf:
        image = pdf.pages[1].Resources.XObject.Im1

        assert image.read_bytes() == b"x"
        assert "/Width" not in image


def test_different_subsets_have_different_names(source, tmp_path):
    first, second = tmp_path / "first.pdf", tmp_path / "second.pdf"
    edit_text(source, first, 0, TITLE, "Şişli", 0)
    edit_text(first, second, 0, TITLE, "Çığ")

    with pikepdf.open(second) as pdf:
        names = [
            str(font.BaseFont)
            for font in pdf.pages[0].Resources.Font.values()
            if "+" in str(font.BaseFont)
        ]

    assert len(names) == len(set(names)) == 2


def test_no_break_space_is_written(source, output):
    edit_text(source, output, 0, TITLE, "a\u00a0b", 0)

    assert "a\u00a0b" in "".join(glyph.text for glyph in glyphs_of(output))
