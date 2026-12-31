import math

import pytest
from layout_samples import content, layout, line_texts, write

from pdf_reme.application.document_layout.page_layout import analyze_layout
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.text import TextRenderingMode, Unresolved


def paragraph(x, top, rows, *, pitch=12):
    return [write(row, x, top - at * pitch) for at, row in enumerate(rows)]


def test_empty_page_has_nothing():
    page = layout()

    assert page.blocks == page.lines == page.words == ()
    assert page.find("a") == ()


def test_words_split_at_gap_and_at_drawn_space():
    page = layout(write("one two", 50, 700), write("three", 90, 700))

    assert [word.text for word in page.words] == ["one", "two", "three"]
    assert line_texts(page) == ["one two three"]


def test_word_across_commands_stays_one_word_with_sources():
    first, second = write("Hel", 50, 700), write("lo", 65, 700, size=10.5)
    page = layout(first, second)

    (word,) = page.words
    assert word.text == "Hello"
    assert [glyph.source.instruction for glyph in word.glyphs] == [
        glyph.source.instruction for glyph in first + second
    ]


def test_drawing_order_does_not_change_reading_order():
    page = layout(write("world", 90, 700), write("hello", 50, 700))

    assert line_texts(page) == ["hello world"]


def test_character_spacing_does_not_split_a_word():
    page = layout(write("spaced", 50, 700, spacing=3))

    assert [word.text for word in page.words] == ["spaced"]


def test_drawn_space_that_is_kerned_away_does_not_split():
    page = layout(write("ab ", 50, 700), write("cd", 60, 700))

    assert [word.text for word in page.words] == ["abcd"]


def test_mixed_sizes_share_a_line():
    page = layout(write("Big", 50, 700, size=18), write("small", 82, 700, size=9))

    assert line_texts(page) == ["Big small"]


def test_superscript_raised_by_rise_stays_on_the_line():
    page = layout(
        write("area m", 50, 700),
        write("2", 80, 700, size=6, rise=4),
        write("end", 90, 700),
    )

    assert line_texts(page) == ["area m2 end"]


def test_superscript_positioned_on_its_own_joins_the_line():
    page = layout(
        write("Einstein wrote mc", 50, 700),
        write("2", 135, 705, size=6),
        write("and left", 142, 700),
    )

    assert line_texts(page) == ["Einstein wrote mc2 and left"]


def test_two_columns_read_left_column_first():
    left = paragraph(50, 700, ["left one here", "left two here"])
    right = paragraph(300, 700, ["right one here", "right two here"])
    page = layout(right[0], left[0], right[1], left[1])

    assert line_texts(page) == [
        "left one here",
        "left two here",
        "right one here",
        "right two here",
    ]
    assert len(page.blocks) == 2


def test_narrow_gutter_over_several_rows_separates_columns():
    # 40 harf 200 birim; iki sütun arasında 12 birim (1,2 em) kalır.
    left = paragraph(50, 700, ["a" * 40] * 4)
    right = paragraph(262, 700, ["b" * 40] * 4)
    page = layout(*left, *right)

    assert line_texts(page) == ["a" * 40] * 4 + ["b" * 40] * 4


def test_drawn_space_at_the_end_of_a_column_does_not_join_the_next():
    """Birçok program satır sonuna boşluk yazar; iki sütunun mürekkebi
    arasında 1,7 em varken boşluk karakteri arayı 1,2 em gösterir."""
    left = paragraph(50, 700, ["a" * 40 + " "] * 2)
    right = paragraph(267, 700, ["b" * 40] * 2)

    assert line_texts(layout(*left, *right)) == ["a" * 40] * 2 + ["b" * 40] * 2


def test_short_line_beside_the_other_column_stands_alone():
    """Paragrafın kısa son satırı veya yan başlık da kendi sütununda kalır:
    komşu satırlar aynı yerde başlıyor."""
    left = paragraph(50, 700, ["a" * 40, "a" * 40, "a" * 40])
    aside = write("bbbb", 262, 688)
    right = paragraph(262, 676, ["b" * 40, "b" * 40])
    page = layout(*left, aside, *right)

    assert "bbbb" in line_texts(page)
    assert ("a" * 40 + " bbbb") not in line_texts(page)


def test_columns_of_different_sizes_are_separate():
    left = paragraph(50, 700, ["a" * 24] * 4)
    # 12 birimlik ara, sağdaki 14 puntoluk metne göre 0,86 em'dir.
    right = [
        write("b" * 20, 182, 700 - 12 * row, size=14) for row in range(4)
    ]

    assert line_texts(layout(*left, *right)) == ["a" * 24] * 4 + ["b" * 20] * 4


def test_list_marker_stays_with_its_text():
    rows = [
        run
        for index in range(4)
        for run in (
            write("•", 50, 700 - 12 * index),
            write("item text here", 65, 700 - 12 * index),
        )
    ]

    assert line_texts(layout(*rows)) == ["• item text here"] * 4


def test_loosely_justified_paragraph_stays_whole():
    """Sözcük araları geniş ama her satırda başka yerdedir."""
    rows = []

    for index, lengths in enumerate(
        [(9, 12, 8), (12, 7, 10), (7, 10, 12), (10, 12, 7), (8, 9, 12)]
    ):
        x = 50

        for length in lengths:
            rows.append(write("x" * length, x, 700 - 12 * index))
            x += length * 5 + 9

    page = layout(*rows)

    assert len(page.lines) == 5


def test_single_wide_word_gap_is_not_a_column():
    page = layout(write("a" * 20, 50, 700), write("b" * 20, 162, 700))

    assert len(page.lines) == 1


def test_heading_across_both_columns_is_read_first():
    heading = write("A heading that runs across both of the columns", 50, 730)
    left = paragraph(50, 700, ["left one here", "left two here", "left three"])
    right = paragraph(170, 700, ["right one here", "right two here", "right 3"])
    page = layout(*right, *left, heading)

    assert line_texts(page)[0].startswith("A heading")
    assert line_texts(page)[1:4] == [
        "left one here",
        "left two here",
        "left three",
    ]


def test_short_cells_read_row_by_row():
    cells = [
        write(f"r{row}c{column}", 50 + column * 100, 700 - row * 30)
        for column in range(3)
        for row in range(3)
    ]
    page = layout(*cells)

    assert [word.text for word in page.words] == [
        f"r{row}c{column}" for row in range(3) for column in range(3)
    ]


def test_copy_drawn_on_top_appears_once():
    below = write("Bold", 50, 700)
    above = write("Bold", 50.3, 700)
    page = layout(below, above)

    (word,) = page.words
    assert word.text == "Bold"
    assert word.glyphs == tuple(above)


def test_neighbouring_equal_letters_are_not_copies():
    page = layout(write("lll iii", 50, 700, size=4))

    assert line_texts(page) == ["lll iii"]


@pytest.mark.parametrize(
    "hidden",
    [
        {"mode": TextRenderingMode.INVISIBLE},
        {"mode": TextRenderingMode.CLIP},
        {"reasons": frozenset({EditabilityReason.HIDDEN_LAYER})},
    ],
)
def test_text_that_is_not_drawn_takes_no_part(hidden):
    page = layout(write("shown", 50, 700), write("ghost", 100, 700, **hidden))

    assert line_texts(page) == ["shown"]
    assert page.find("ghost") == ()
    assert page.has_hidden_match("ghost")
    assert not page.has_hidden_match("shown")


def test_text_outside_the_page_is_hidden():
    page = layout(write("shown", 50, 700), write("outside", 700, 700))

    assert line_texts(page) == ["shown"]
    assert page.has_hidden_match("out side")


def test_stroked_text_is_visible():
    page = layout(write("outline", 50, 700, mode=TextRenderingMode.STROKE))

    assert line_texts(page) == ["outline"]


def test_unknown_character_forms_a_word_without_text():
    page = layout(write(["a", Unresolved.UNKNOWN, "c"], 50, 700))

    (word,) = page.words
    assert word.text is Unresolved.UNKNOWN
    assert page.lines[0].text is Unresolved.UNKNOWN
    assert page.blocks[0].text is Unresolved.UNKNOWN
    assert page.find("ac") == ()
    assert len(page.find("a")) == 1


@pytest.mark.parametrize("angle", [30, 90, 180, 270, 359.95])
def test_rotated_text_reads_as_one_line(angle):
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    page = layout(
        write("turned", 300, 400, angle=angle),
        write("text", 300 + 35 * cos, 400 + 35 * sin, angle=angle),
    )

    assert line_texts(page) == ["turned text"]


def test_margin_text_is_read_after_the_body():
    page = layout(
        write("arXiv stamp", 30, 300, angle=90),
        *paragraph(80, 700, ["body text of the page"] * 3),
    )

    assert line_texts(page)[-1] == "arXiv stamp"


@pytest.mark.parametrize(
    "run",
    [
        write("flat", 50, 700, size=0),
        write("tiny", 50, 700, size=1e-9),
        write("far", 1e300, -1e300),
        write("huge", 50, 700, size=1e6),
    ],
)
def test_degenerate_geometry_does_not_crash(run):
    page = layout(run, write("fine", 50, 100))

    page.glyph_at(run[0].origin)
    assert page.find("fine")


def test_every_stage_of_the_analysis_can_be_cancelled():
    page = content(*(write("satır", 60, 700 - 20 * row) for row in range(3)))
    checks = []
    analyze_layout(page, lambda: checks.append(None))

    for allowed in range(len(checks)):
        remaining = iter(range(allowed))

        with pytest.raises(StopIteration):
            analyze_layout(page, lambda left=remaining: next(left))

    assert len(checks) > 3
