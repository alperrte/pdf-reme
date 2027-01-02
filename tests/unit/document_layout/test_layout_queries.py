import pytest
from layout_samples import center, layout, write

from pdf_reme.domain.document.geometry import Box, Point, Quad

# 10 puntoda i. harfin ortası.


def at(x, index, y=700):
    return Point(x + 5 * index + 2.5, y + 3)


def test_word_at_picks_the_third_of_eight_equal_words():
    runs = [write("same", 50 + 30 * index, 700) for index in range(8)]
    page = layout(*runs)

    selection = page.word_at(at(110, 1))

    assert selection.glyphs == tuple(runs[2])


def test_point_between_words_is_nothing():
    page = layout(write("one", 50, 700), write("two", 80, 700))

    assert page.glyph_at(Point(72, 703)) is None
    assert page.word_at(Point(72, 703)) is None
    assert page.word_at(Point(300, 300)) is None


def test_spacing_between_letters_belongs_to_the_letter():
    run = write("ab", 50, 700, spacing=4)

    assert layout(run).glyph_at(Point(57, 703)) is run[0]


def test_drawn_space_is_hit_but_is_no_word():
    run = write("a b", 50, 700)
    page = layout(run)

    assert page.glyph_at(at(50, 1)) is run[1]
    assert page.word_at(at(50, 1)) is None


def test_selection_takes_text_between_points():
    run = write("alpha beta gamma", 50, 700)
    page = layout(run)

    selection = page.select_between(at(50, 12), at(50, 6))

    assert selection.glyphs == tuple(run[6:13])


def test_selection_drops_spaces_at_the_ends():
    run = write("ab cd", 50, 700)

    selection = layout(run).select_between(at(50, 1), at(50, 2))

    assert selection.glyphs == (run[1],)


def test_selection_of_only_a_space_is_nothing():
    page = layout(write("a b", 50, 700))

    assert page.select_between(at(50, 1), at(50, 1)) is None


def test_selection_across_lines_follows_the_reading_order():
    first = write("first", 50, 700)
    second = write("second", 50, 688)
    column = write("column", 300, 700)
    page = layout(first, second, column)

    assert page.select_between(at(50, 1), at(50, 0, y=688)).glyphs == (
        *first[1:],
        second[0],
    )
    assert page.select_between(at(50, 0), at(300, 0)).glyphs == (
        *first,
        *second,
        column[0],
    )


def test_find_returns_every_occurrence_in_display_order():
    low = write("word", 50, 500)
    right = write("word", 300, 700)
    left = write("word word", 50, 700)
    page = layout(low, right, left)

    found = page.find("word")

    assert [selection.glyphs for selection in found] == [
        tuple(left[:4]),
        tuple(left[5:]),
        tuple(right),
        tuple(low),
    ]


def test_find_matches_a_space_that_is_not_drawn():
    first, second = write("two", 50, 700), write("words", 70, 700)

    (found,) = layout(first, second).find("  two   words ")

    assert found.glyphs == tuple(first + second)


def test_find_includes_drawn_spaces_between_words():
    run = write("a bc d", 50, 700)

    (found,) = layout(run).find("a bc d")

    assert found.glyphs == tuple(run)


def test_find_does_not_cross_lines():
    page = layout(write("two", 50, 700), write("words", 50, 688))

    assert page.find("two words") == ()


def test_find_does_not_overlap_matches():
    assert len(layout(write("aaaa", 50, 700)).find("aa")) == 2


def test_ligature_is_found_whole_but_not_by_half():
    run = write(["\ufb01", "n", "d"], 50, 700)
    page = layout(run)

    (found,) = page.find("find")

    assert found.glyphs == tuple(run)
    assert page.find("ind") == ()
    assert page.find("f") == ()


@pytest.mark.parametrize("query", ["", "   "])
def test_blank_query_finds_nothing(query):
    page = layout(write("a b", 50, 700))

    assert page.find(query) == ()
    assert not page.has_hidden_match(query)


@pytest.mark.parametrize(
    ("rotation", "expected"),
    [
        (0, Box(50, 98, 60, 108)),
        (90, Box(98, 540, 108, 550)),
        (180, Box(540, 692, 550, 702)),
        (270, Box(692, 50, 702, 60)),
    ],
)
def test_queries_use_display_space(rotation, expected):
    run = write("ab", 50, 100)
    page = layout(run, rotation=rotation)

    (found,) = page.find("ab")
    (box,) = page.selection_box(found)

    assert box == expected
    assert page.word_at(center(box)).glyphs == tuple(run)


def test_selection_box_of_slanted_text_turns_with_it():
    run = write("slanted", 300, 400, angle=30)
    page = layout(run)

    (found,) = page.find("slanted")
    (area,) = page.selection_box(found)

    assert isinstance(area, Quad)
    assert area.bottom_right.y > area.bottom_left.y
    for glyph, corner in (
        (run[0], area.bottom_left),
        (run[-1], area.top_right),
    ):
        expected = (
            glyph.quad.bottom_left
            if corner is area.bottom_left
            else glyph.quad.top_right
        )
        assert (corner.x, corner.y) == pytest.approx((expected.x, expected.y))


def test_selection_box_has_one_area_per_line():
    page = layout(write("one", 50, 700), write("two", 50, 688))
    first, second = page.find("one")[0], page.find("two")[0]
    both = type(first)(first.glyphs + second.glyphs)

    assert page.selection_box(both) == (
        Box(50, 698, 65, 708),
        Box(50, 686, 65, 696),
    )


@pytest.mark.parametrize(
    ("word", "taken"),
    [
        ("alpha", "alpha "),
        ("beta", "beta "),
        # Son sözcüğün ardında boşluk yoktur.
        ("gamma", "gamma"),
        # Sözcüğün parçası silinince boşluk yerinde kalır.
        ("eta", "eta"),
        ("alpha beta gamma", "alpha beta gamma"),
    ],
)
def test_deleted_word_takes_the_space_it_would_leave(word, taken):
    page = layout(write("alpha beta gamma", 50, 700))
    (selection,) = page.find(word)

    widened = page.with_word_space(selection)

    assert "".join(glyph.text for glyph in widened.glyphs) == taken


def test_deleted_word_leaves_a_space_of_another_command():
    page = layout(write("alpha", 50, 700), write(" beta", 75, 700))
    (selection,) = page.find("alpha")

    assert page.with_word_space(selection) == selection
