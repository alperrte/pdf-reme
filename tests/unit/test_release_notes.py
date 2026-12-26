import pytest

from pdf_reme.presentation.release_notes import short_notes

_BODY = """## 🇹🇷 Türkçe

### Önemli not

Bu sürüm uzun bir açıklamayla başlar.

### Yenilikler

- **Renk modu:** Belgeyi [gri](https://example.com) yapın.
- `kod` ve *vurgu*, ama dosya_adi_korunur.
* ![resim](https://example.com/a.png) <b>Kalın</b> madde
- Üç
- Dört
- Beş
- Altı
- Yedi

---

## 🇬🇧 English

- English item
"""


def test_first_six_bullets_of_the_interface_language():
    assert short_notes(_BODY, "tr") == [
        "Renk modu: Belgeyi gri yapın.",
        "kod ve vurgu, ama dosya_adi_korunur.",
        "Kalın madde",
        "Üç",
        "Dört",
        "Beş",
    ]
    assert short_notes(_BODY, "en") == ["English item"]


def test_without_bullets_or_sections_plain_lines_are_used():
    body = (
        "# Başlık\r\n<!--\r\ngizli\r\n-->\r\n| a | b |\r\n|---|---|\r\n"
        "[Günlük](https://a.example) · [Rapor](https://b.example)\r\n"
        "```\r\nkod bloğu\r\n```\r\n> Alıntı https://example.com\r\n***\r\n"
    )

    assert short_notes(body, "en") == ["Alıntı"]


def test_long_line_is_cut_at_a_word():
    line = short_notes("- " + "kelime " * 40, "tr")[0]

    assert len(line) <= 141
    assert line.endswith("kelime…")


@pytest.mark.parametrize("body", ["", "## Başlık\n\n---"])
def test_nothing_to_show(body):
    assert short_notes(body, "tr") == []
