"""Seçimin panoya yazılacak metni."""

import pytest
from layout_samples import layout, write

from pdf_reme.application.document_layout.selected_text import (
    UNKNOWN_LETTER,
    copied_text,
)


def _copied(*runs):
    page = layout(*runs)

    return copied_text(page, page.select_all())


def test_lines_are_copied_in_reading_order():
    found = _copied(
        write("İkinci satır ığüşöç", 50, 680),
        write("Birinci ÇĞİÖŞÜ", 50, 700),
    )

    assert found.text == "Birinci ÇĞİÖŞÜ\nİkinci satır ığüşöç"
    assert found.is_complete


def test_columns_are_not_mixed():
    left = [
        write(f"sol satır {row}", 50, 700 - 14 * row) for row in range(6)
    ]
    right = [
        write(f"sağ satır {row}", 330, 700 - 14 * row) for row in range(6)
    ]

    assert _copied(*left, *right).text.split("\n") == [
        *(f"sol satır {row}" for row in range(6)),
        *(f"sağ satır {row}" for row in range(6)),
    ]


def test_undrawn_word_spaces_are_copied_once():
    """Sözcükleri boşluk çizmeden ayıran belgede de sözcükler bitişmez."""
    first = write("Ad", 50, 700)
    gap = first[-1].quad.bounds.right + 4

    assert _copied(first, write("Soyad", gap, 700)).text == "Ad Soyad"
    assert _copied(write("Ad  Soyad ", 50, 700)).text == "Ad  Soyad"


@pytest.mark.parametrize(
    ("drawn", "copied"),
    [
        ("\ufb01yat", "fiyat"),
        ("s\u0327eker", "şeker"),
        # Anlamı başka olan uyumluluk harfleri değişmez.
        ("m²", "m²"),
    ],
)
def test_letters_are_copied_as_they_are_typed(drawn, copied):
    assert _copied(write(drawn, 50, 700)).text == copied


def test_unknown_letters_are_marked_and_not_guessed():
    private = _copied(write("a\ue000b", 50, 700))

    assert private.text == f"a{UNKNOWN_LETTER}b"
    assert not private.is_complete
    assert private.has_letters
    assert not _copied(write("\ue000\ue001", 50, 700)).has_letters
