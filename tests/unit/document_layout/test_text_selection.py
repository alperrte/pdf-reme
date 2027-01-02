"""Birden çok satırı kapsayan seçim."""

import pytest
from layout_samples import center, layout, write

from pdf_reme.domain.document.geometry import Point


@pytest.fixture
def page():
    return layout(
        write("birinci satır", 50, 700),
        write("ikinci satır", 50, 688),
        write("üçüncü satır", 50, 676),
    )


def at(page, word, nth=0):
    found = page.find(word)[nth]

    return center(page.selection_box(found)[0])


def lines(page, selection):
    return [
        "".join(glyph.text for glyph in line)
        for line in page.lines_of(selection)
    ]


def test_selection_runs_over_the_lines_between_two_points(page):
    start, end = at(page, "irinci"), at(page, "üçüncü")
    selection = page.select_between(start, end)

    assert lines(page, selection) == ["nci satır", "ikinci satır", "üçün"]


def test_direction_of_the_drag_does_not_matter(page):
    start, end = at(page, "irinci"), at(page, "üçüncü")

    assert page.select_between(start, end) == page.select_between(end, start)


def test_point_past_the_end_of_a_line_selects_to_its_end(page):
    start = at(page, "ikinci")
    selection = page.select_between(start, Point(500, start.y))

    assert lines(page, selection) == ["nci satır"]


def test_points_outside_the_text_choose_the_nearest_letters(page):
    selection = page.select_between(Point(10, 790), Point(590, 10))

    assert selection == page.select_all()


def test_two_points_in_an_empty_area_select_nothing(page):
    assert page.select_between(Point(500, 100), Point(520, 90)) is None
    assert layout().select_between(Point(1, 1), Point(90, 90)) is None


def test_one_letter_is_selected_when_both_ends_are_on_it(page):
    spot = at(page, "ikinci")

    assert len(page.select_between(spot, spot).glyphs) == 1


def test_drawn_spaces_at_line_ends_are_left_out():
    page = layout(write("bir ", 50, 700), write("iki ", 50, 688))

    assert lines(page, page.select_all()) == ["bir", "iki"]


def test_columns_are_selected_in_reading_order():
    page = layout(
        *(write(f"sol {n} metin", 50, 700 - 12 * n) for n in range(6)),
        *(write(f"sağ {n} metin", 350, 700 - 12 * n) for n in range(6)),
    )
    texts = lines(page, page.select_all())

    assert texts == [
        *(f"sol {n} metin" for n in range(6)),
        *(f"sağ {n} metin" for n in range(6)),
    ]


def test_whole_line_of_a_word(page):
    [word] = page.find("ikinci")

    assert page.line_of(word).text == "ikinci satır"


def test_page_without_text_has_nothing_to_select():
    assert layout().select_all() is None


def test_area_of_a_line_does_not_depend_on_what_was_measured_before(page):
    """Tamamı seçilen satırın alanı saklanır; bir parçasınınki ona
    karışmaz."""
    everything = page.select_all()
    part = page.find("satır")[0]
    whole = page.selection_box(everything)

    assert len(whole) == 3
    assert page.selection_box(part)[0].left > whole[0].left
    assert page.selection_box(part)[0].right == whole[0].right
    assert page.selection_box(everything) == whole


def test_one_line_is_told_from_several(page):
    assert page.is_on_one_line(page.find("birinci satır")[0])
    assert not page.is_on_one_line(page.select_all())
