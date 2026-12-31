"""Seçimin komuttaki devamı."""

import pytest

from pdf_reme.domain.document.text import Unresolved
from pdf_reme.infrastructure.pdf.editing.text_flow import (
    NextLetter,
    continuation,
)

SPACE = 0.28


def letters(text, space=SPACE):
    """Boşluklar tek boşluk enindedir; harfler bitişiktir."""
    found, spaces = [], 0

    for letter in text:
        if letter == " ":
            spaces += 1
        else:
            found.append(
                NextLetter(
                    letter, spaces * space, space if spaces else 0.0, spaces
                )
            )
            spaces = 0

    return found


@pytest.mark.parametrize(
    ("last", "following", "moving"),
    [
        ("a", "", ""),
        ("a", "bc", "bc"),
        ("a", "bc de fg", "bcdefg"),
        # İki boşluk, çizilmiş tek boşluktan ve yarım em'den geniştir.
        ("a", "b cd  ef", "bcd"),
        # Etiket, tutar ve tarih yerinde kalır; kelimenin kalanı kalmaz.
        ("a", "b: cd", "b:"),
        (":", " cd ef", ""),
        ("a", "b cd: ef", "b"),
        ("a", "b 12,50", "b"),
        ("a", "b 12,50 TL", "b"),
        ("a", "b 12,50 €", "b"),
        ("a", "b 12.03.2026", "b"),
        # Cümledeki sayı metnin parçasıdır.
        ("a", "b 12 cd", "b12cd"),
        ("a", "b in 1998.", "bin1998."),
        # İçindekiler satırının noktaları ve sayfa numarası.
        ("a", "b cd ... 14", "bcd"),
        ("a", "b cd . . . 14", "bcd"),
        ("a", "b cd...... ef", "bcd"),
        ("a", "b cd...14", "bcd"),
        # Cümledeki üç nokta içindekiler satırı değildir.
        ("a", "b... cd ef", "b...cdef"),
        ("a", "b ... cd ef", "b...cdef"),
        ("a", "b...", "b..."),
        # Formda doldurulacak çizgi.
        ("a", "b ___ cd", "b"),
        ("a", "b 12 kg", "b"),
        ("a", "b 12 Kg", "b"),
        ("a", "b 90 km/h", "b"),
        ("a", "b 15 Euro", "b"),
    ],
)
def test_only_the_same_flow_moves(last, following, moving):
    assert continuation(last, letters(following)) == len(moving)


def test_gaps_decide_without_drawn_spaces():
    word = NextLetter("b", 0.3, 0.0)

    assert continuation("a", [word]) == 1
    assert continuation("a", [NextLetter("b", 0.6, 0.0)]) == 0
    assert continuation("a", [NextLetter("b", -0.3, 0.0), word]) == 0
    # Fontun kendi boşluğu yarım em'den geniş olabilir.
    assert continuation("a", [NextLetter("b", 0.6, 0.6)]) == 1


def test_two_narrow_spaces_continue_only_a_finished_sentence():
    assert continuation("a", letters("b  cd", space=0.2)) == 1
    assert continuation("a", letters("b words.  cd", space=0.2)) == 9
    assert continuation("a", letters("b!  cd", space=0.2)) == 4


@pytest.mark.parametrize("ending", ["No.", "Dept.", "2024.", "words)", "."])
def test_an_uncertain_sentence_end_holds_the_rest(ending):
    following = letters(f" {ending}  cd", space=0.2)

    assert continuation("a", following) == len(ending)


def test_unreadable_letters_stop_the_flow_at_the_word():
    unknown = NextLetter(Unresolved.UNKNOWN, 0.3, 0.0)

    assert continuation("a", [*letters("b"), unknown]) == 1


def test_long_commands_are_read_in_linear_time():
    assert continuation("a", letters("bc . " * 50_000)) == 150_000
