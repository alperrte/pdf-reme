"""İçerik okuyucusundan çıkan sayfaların düzeni. 10 puntoda her harf 5 birim
ilerler."""

import pytest
from page_content_samples import add_form, read_page, simple_font, write_page
from pikepdf import Array, Name

from pdf_reme.application.document_layout import analyze_layout
from pdf_reme.domain.document.geometry import Point

_ROTATIONS = [0, 90, 180, 270]


def layout_of(path, *streams, change=None):
    content = read_page(write_page(path, *streams, change=change))

    return analyze_layout(content)


def show(x, y, text, size=10):
    return b"BT /F1 %d Tf %d %d Td (%s) Tj ET " % (size, x, y, text.encode())


def center(box):
    return Point((box.left + box.right) / 2, (box.bottom + box.top) / 2)


def instructions(glyphs):
    return [glyph.source.instruction for glyph in glyphs]


def test_word_across_streams_operators_and_fonts_stays_one_word(tmp_path):
    def second_font(pdf):
        pdf.pages[0].obj.Resources.Font.F2 = simple_font()

    page = layout_of(
        tmp_path / "split.pdf",
        b"BT /F1 10 Tf 12 TL 50 700 Td (Ed) Tj [(it) -20 (ab)] TJ",
        b"/F2 10 Tf (le) Tj (text) ' ET",
        change=second_font,
    )

    first, second = page.lines
    assert first.text == "Editable"
    assert second.text == "text"
    (word,) = first.words
    assert len(set(instructions(word.glyphs))) == 3
    assert {glyph.style.font.name for glyph in word.glyphs} == {"/F1", "/F2"}


def test_character_and_word_spacing_keep_words_whole(tmp_path):
    page = layout_of(
        tmp_path / "spacing.pdf",
        b"BT /F1 10 Tf 3 Tc 8 Tw 50 700 Td (wide gaps here) Tj ET",
    )

    assert [word.text for word in page.words] == ["wide", "gaps", "here"]


def test_two_columns_keep_reading_order_and_sources(tmp_path):
    rows = [
        (50, 700, "left column first line"),
        (320, 700, "right column first line"),
        (50, 688, "left column second line"),
        (320, 688, "right column second line"),
    ]
    page = layout_of(
        tmp_path / "columns.pdf", b"".join(show(*row) for row in rows)
    )

    assert [line.text for line in page.lines] == [
        rows[0][2],
        rows[2][2],
        rows[1][2],
        rows[3][2],
    ]
    # Her satır tek komuttandır; komut sırası `BT … ET` başına beştir.
    assert [
        set(instructions(line.glyphs)) for line in page.lines
    ] == [{3}, {13}, {8}, {18}]


@pytest.mark.parametrize("rotation", _ROTATIONS)
def test_rotated_cropped_page_is_searched_and_hit_as_shown(tmp_path, rotation):
    def turn(pdf):
        page = pdf.pages[0].obj
        page.Rotate = rotation
        page.CropBox = Array([20, 30, 520, 730])

    # Yazı ekranda dik dursun diye sayfa dönüşü metin matrisiyle geri alınır.
    matrix, shown_at = {
        0: (b"1 0 0 1 120 230", (100, 200)),
        90: (b"0 1 -1 0 320 130", (100, 200)),
        180: (b"-1 0 0 -1 420 530", (100, 200)),
        270: (b"0 -1 1 0 220 630", (100, 200)),
    }[rotation]
    page = layout_of(
        tmp_path / "rotated.pdf",
        b"BT /F1 10 Tf " + matrix + b" Tm (turned words) Tj ET",
        change=turn,
    )

    (found,) = page.find("turned words")
    (box,) = page.selection_box(found)
    x, y = shown_at
    assert (box.left, box.bottom) == pytest.approx((x, y - 2))
    assert (box.right, box.top) == pytest.approx((x + 60, y + 8))
    assert page.word_at(Point(x + 40, y + 3)).text == "words"


def test_eight_equal_words_are_told_apart(tmp_path):
    page = layout_of(
        tmp_path / "repeated.pdf",
        b"".join(show(50 + 40 * index, 700, "total") for index in range(8)),
    )

    selection = page.word_at(Point(50 + 40 * 2 + 12, 703))

    assert selection.text == "total"
    assert set(instructions(selection.glyphs)) == {13}
    assert len(page.find("total")) == 8


def test_shared_form_uses_are_separate_occurrences(tmp_path):
    def form(pdf):
        add_form(pdf, "/Fm1", show(0, 0, "shared"))

    page = layout_of(
        tmp_path / "forms.pdf",
        b"q 1 0 0 1 50 700 cm /Fm1 Do Q q 1 0 0 1 50 500 cm /Fm1 Do Q",
        change=form,
    )

    upper, lower = page.find("shared")
    assert upper.glyphs[0].source.form_path != lower.glyphs[0].source.form_path
    assert page.word_at(Point(55, 503)).glyphs == lower.glyphs


def test_invisible_text_is_neither_found_nor_hit(tmp_path):
    page = layout_of(
        tmp_path / "invisible.pdf",
        show(50, 700, "seen") + b"BT /F1 10 Tf 3 Tr 50 500 Td (ghost) Tj ET",
    )

    assert page.find("ghost") == ()
    assert page.has_hidden_match("ghost")
    assert page.word_at(Point(55, 503)) is None
    assert [word.text for word in page.words] == ["seen"]


def test_fake_bold_gives_one_word_and_the_top_copy(tmp_path):
    page = layout_of(
        tmp_path / "bold.pdf",
        show(50, 700, "Bold") + b"BT /F1 10 Tf 50.2 700 Td (Bold) Tj ET",
    )

    (word,) = page.words
    top = page.glyph_at(Point(52, 703))
    assert word.text == "Bold"
    assert top.source.instruction == 8


def test_unreadable_font_leaves_words_without_text(tmp_path):
    def unknown(pdf):
        font = pdf.pages[0].obj.Resources.Font.F1
        font.Encoding = Name("/Uydurma")

    page = layout_of(tmp_path / "unknown.pdf", show(50, 700, "xy"), change=unknown)

    assert page.find("xy") == ()
