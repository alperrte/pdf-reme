"""Sağdan sola yazıların ekran sırası."""

import pytest

from pdf_reme.application.bates.bidi import embedding_levels, visual_order
from pdf_reme.application.bates.options import BatesFormat


def _shown(text):
    return "".join(text[i] for i in visual_order(embedding_levels(text)))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ZETA-000123", "ZETA-000123"),
        ("", ""),
        # Numaranın rakamları hiçbir yazıda ters çevrilmez.
        ("אבג-000123", "000123-גבא"),
        ("عقد 12/34", "12/34 دقع"),
        # Parantez ekranda yer değiştirir; yazı tipi aynasını çizer.
        ("אב (ג) 12", "12 )ג( בא"),
        ("אב (XY) 12", "12 )XY( בא"),
        # Belgenin yönünü ilk harf belirler.
        ("DAVA אבג 7", "DAVA 7 גבא"),
        ("₺12-אב", "בא-₺12"),
    ],
)
def test_visual_order(text, expected):
    assert _shown(text) == expected


def test_every_character_is_shown_exactly_once():
    text = "a(ב[1,2]%ג){د}٣-"
    order = visual_order(embedding_levels(text))

    assert sorted(order) == list(range(len(text)))


@pytest.mark.parametrize("affix", ["תיק-", "العقد ", "می\u200cخواهم"])
def test_right_to_left_affix_is_accepted(affix):
    assert BatesFormat(affix, digits=1).text(5) == f"{affix}5"
