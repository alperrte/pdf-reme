"""Belgede arama: aranabilir metin, Türkçe harf kuralları ve eşleşmenin
harflerine dönüş."""

import pytest
from layout_samples import content, layout, write

from pdf_reme.application.document_layout.text_search import (
    SearchQuery,
    has_letters,
    has_unknown,
)
from pdf_reme.domain.document.selection import glyph_key
from pdf_reme.domain.document.text import TextRenderingMode, Unresolved

INVISIBLE = TextRenderingMode.INVISIBLE


def found(text, query, **options):
    return [
        text[start:end]
        for start, end in SearchQuery(query, **options).find(text)
    ]


def found_on(page, query, **options):
    """Eşleşen harflerin metni; sayfadaki sırayla."""
    return [
        "".join(
            glyph.text
            for glyph in page.search_text.glyphs(start, end)
        )
        for start, end in SearchQuery(query, **options).find(
            page.search_text.text
        )
    ]


@pytest.mark.parametrize(
    "query",
    ["istanbul", "İstanbul", "İSTANBUL", "ISTANBUL"],
)
def test_all_spellings_of_istanbul_are_found_by_turkish_queries(query):
    text = "İstanbul İSTANBUL istanbul"

    # Noktasız "I" ile yazılan sorgu da her yazımı bulur.
    expected = {
        "istanbul": ["İstanbul", "İSTANBUL", "istanbul"],
        "İstanbul": ["İstanbul", "İSTANBUL", "istanbul"],
        "İSTANBUL": ["İstanbul", "İSTANBUL", "istanbul"],
        "ISTANBUL": ["istanbul"],
    }[query]

    assert found(text, query) == expected


def test_a_lower_case_i_finds_both_capital_letters():
    assert found("ISTANBUL INFO Info", "info") == ["INFO", "Info"]
    assert found("ISTANBUL", "istanbul") == ["ISTANBUL"]


def test_dotless_i_is_not_a_dotted_one():
    assert found("IĞDIR ığdır iğdir", "ığdır") == ["IĞDIR", "ığdır"]
    assert found("IĞDIR ığdır iğdir", "IĞDIR") == ["IĞDIR", "ığdır", "iğdir"]
    assert found("ışık isik IŞIK", "ışık") == ["ışık", "IŞIK"]
    assert found("ışık", "işik") == []


@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("İzmir", "izmir"),
        ("İletişim", "iletişim"),
        ("İLETİŞİM", "iletişim"),
        ("Şirket", "şirket"),
        ("ŞİRKET", "şirket"),
        ("Çağrı", "çağrı"),
        ("ÇAĞRI", "çağrı"),
        ("Ölçüm", "ölçüm"),
        ("ÖLÇÜM", "ölçüm"),
        ("Straße", "STRAẞE"),
        ("ΟΔΟΣ οδός οδος", "οδος"),
    ],
)
def test_case_is_ignored_for_other_letters(text, query):
    assert found(text, query)[0].casefold()[:1]


def test_accents_are_not_ignored():
    assert found("olcum ölçüm", "ölçüm") == ["ölçüm"]
    assert found("olcum ölçüm", "olcum") == ["olcum"]


def test_match_case_distinguishes_every_letter():
    text = "İstanbul İSTANBUL istanbul ISTANBUL"

    for word in text.split():
        assert found(text, word, match_case=True) == [word]


def test_whole_word_does_not_match_inside_a_word():
    text = "kar karar kar. (kar) kar1 kar_ ak-kar"

    assert len(found(text, "kar")) == 7
    assert len(found(text, "kar", whole_word=True)) == 4


def test_turkish_suffix_after_an_apostrophe_is_another_word():
    assert found("İzmir'de İzmirli", "izmir", whole_word=True) == ["İzmir"]
    assert found("İzmir’de", "İzmir'de") == ["İzmir’de"] or found_on(
        layout(write("İzmir’de", 50, 700)), "İzmir'de"
    ) == ["İzmir’de"]


@pytest.mark.parametrize("query", ["", "   ", "\n\t", "\u200b"])
def test_nothing_is_searched_for_an_empty_query(query):
    assert SearchQuery(query).is_empty
    assert SearchQuery(query).find("her şey") == []


def test_query_is_not_a_pattern():
    assert found("a.c abc (x) [1]", "a.c") == ["a.c"]
    assert found("a.c abc (x) [1]", "(x) [1]") == ["(x) [1]"]


def test_decomposed_and_composed_letters_are_the_same():
    page = layout(write(["S", "\u0327", "irket"], 50, 700))

    assert found_on(page, "Şirket") == ["S\u0327irket"]
    assert found_on(layout(write("Şirket", 50, 700)), "S\u0327irket") == [
        "Şirket"
    ]


def test_combining_dot_after_a_small_i_is_a_plain_i():
    assert found_on(layout(write("istanbul", 50, 700)), "i\u0307stanbul") == [
        "istanbul"
    ]


@pytest.mark.parametrize(
    ("text", "query"),
    [("10⁻³", "10-3"), ("x⁻¹", "x-1"), ("a﹘b", "a-b"), ("ŉ", "'n")],
)
def test_dashes_and_quotes_hidden_in_other_letters_are_found(text, query):
    page = layout(write(text, 50, 700))

    assert found_on(page, query) == [text]


def test_half_of_a_ligature_gives_the_whole_glyph():
    page = layout(write(["o", "ﬃ", "c", "e"], 50, 700))

    assert found_on(page, "office") == ["oﬃce"]
    assert found_on(page, "of") == ["oﬃ"]
    # Aynı birleşik harfin içindeki iki geçiş ayrı eşleşmelerdir.
    assert found_on(page, "f") == ["ﬃ", "ﬃ"]


def test_word_split_over_operators_and_gaps_is_one_word():
    page = layout(
        write("Öl", 50, 700),
        write("çüm", 60, 700),
        write("sonucu", 90, 700),
    )

    assert found_on(page, "ölçüm sonucu") == ["Ölçümsonucu"]


def test_drawn_spaces_belong_to_the_match():
    page = layout(write("ölçüm  sonucu", 50, 700))

    assert found_on(page, "ölçüm sonucu") == ["ölçüm  sonucu"]


@pytest.mark.parametrize(
    "line",
    [
        ["foo", " ", "\u200b", " ", "bar"],
        ["foo ", " ", "bar"],
        ["foo", " ", " bar"],
        ["foo  bar"],
    ],
)
def test_consecutive_spaces_are_searched_as_one(line):
    page = layout(write(line, 50, 700))

    visible = "".join(line).replace("\u200b", "")

    assert found_on(page, "foo bar") == [visible]
    assert found_on(page, "foo  bar") == [visible]


def test_a_space_before_the_line_end_is_not_a_second_one():
    page = layout(
        write(["uzun", " ", "\u200b"], 50, 700), write("cümle", 50, 688)
    )

    assert len(found_on(page, "uzun cümle")) == 1


def test_phrase_continues_on_the_next_line_of_its_block():
    page = layout(
        write("Bu belge uzun bir", 50, 700),
        write("cümle içerir", 50, 688),
    )

    assert found_on(page, "uzun bir cümle") == ["uzun bircümle"]


def test_soft_hyphen_joins_the_word_over_lines():
    page = layout(
        write("Bu belgede uzun söz\u00ad", 50, 700),
        write("cükler vardır", 50, 688),
    )

    assert found_on(page, "sözcükler") == ["sözcükler"]


def test_columns_are_not_read_across():
    left = [
        write(f"sol sütun satır {n}", 50, 700 - 12 * n) for n in range(6)
    ]
    right = [
        write(f"sağ sütun satır {n}", 350, 700 - 12 * n) for n in range(6)
    ]
    page = layout(*left, *right)

    assert found_on(page, "sol sütun satır 0 sağ") == []
    assert found_on(page, "sol sütun satır 5 sağ") == []
    assert len(found_on(page, "sütun satır")) == 12
    text = page.search_text.text
    assert text.index("sol sütun satır 5") < text.index("sağ sütun satır 0")


def test_repeated_words_are_separate_occurrences():
    page = layout(
        write("aynı aynı", 50, 700), write("aynı", 50, 400)
    )
    spans = SearchQuery("aynı").find(page.search_text.text)
    keys = [
        glyph_key(page.search_text.glyphs(*span)[0]) for span in spans
    ]

    assert len(spans) == len(set(keys)) == 3
    assert len({page.match_boxes(*span) for span in spans}) == 3


def test_rotated_text_is_found_where_it_is_drawn():
    page = layout(write("dikey yazı", 300, 300, angle=90))
    [span] = SearchQuery("yazı").find(page.search_text.text)
    [area] = page.match_boxes(*span)

    assert page.match_selection(*span).text == "yazı"
    assert area.top - area.bottom > area.right - area.left


def test_text_of_a_rotated_page_is_read_upright():
    page = layout(write("dikey", 300, 300, angle=90), rotation=90)

    assert found_on(page, "dikey") == ["dikey"]


def test_unknown_letter_never_matches():
    page = layout(write(["a", Unresolved.UNKNOWN, "b", "c"], 50, 700))
    text = page.search_text.text

    assert has_unknown(text)
    assert found(text, "ab") == []
    assert found(text, "a b") == []
    assert found(text, "\0") == []
    assert found(text, "bc") == ["bc"]
    # Okunamayan harfin sözcüğün parçası olmadığı söylenemez.
    assert found(text, "bc", whole_word=True) == []


def test_private_use_letters_are_unknown():
    page = layout(write(["a", "\ue001", "b"], 50, 700))

    assert has_unknown(page.search_text.text)


def test_a_few_invisible_letters_are_not_searched():
    page = layout(
        write("görünen yazı", 50, 700),
        write("gizli", 50, 600, mode=INVISIBLE),
    )

    assert found_on(page, "gizli") == []


def test_text_of_a_scanned_page_is_found_but_not_selectable():
    page = layout(
        write("taranmış sayfanın metni", 50, 700, mode=INVISIBLE),
        write("ikinci satır", 50, 680, mode=INVISIBLE),
    )
    [span] = SearchQuery("sayfanın").find(page.search_text.text)

    assert len(page.match_boxes(*span)) == 1
    assert page.match_selection(*span) is None
    assert page.select_all() is None
    assert page.words == ()


def test_overprinted_letters_are_found_once():
    page = layout(
        write("kalın", 50, 700), write("kalın", 50.2, 700)
    )

    assert found_on(page, "kalın") == ["kalın"]


def test_page_without_text_has_no_letters():
    assert not has_letters(layout().search_text.text)
    assert not has_letters(layout(write("- • -", 50, 700)).search_text.text)
    assert has_letters(layout(write("1", 50, 700)).search_text.text)


def test_text_is_the_same_each_time_it_is_read():
    runs = [write("aynı içerik", 50, 700), write("ikinci", 50, 640)]

    assert (
        layout(*runs).search_text.text == layout(*runs).search_text.text
    )
    assert content(*runs).glyphs
