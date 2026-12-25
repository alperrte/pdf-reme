"""Bates numarasında ₺, sağdan sola ve Asya yazıları."""

import pikepdf
import pytest
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.bates.errors import BatesError, BatesErrorReason
from pdf_reme.application.bates.options import (
    BatesFont,
    BatesFormat,
    BatesOptions,
    BatesStyle,
)
from pdf_reme.application.bates.plan import plan_numbers
from pdf_reme.infrastructure.pdf.bates.font import load_fonts
from pdf_reme.infrastructure.pdf.bates.pipeline import PdfBatesPipeline

_LEFT_TO_RIGHT = {
    "lira": "₺ TUTAR-",
    "russian": "Договор-",
    "greek": "Σύμβαση-",
    "vietnamese": "Hợp đồng-",
    "armenian": "Պայմանագիր-",
    "georgian": "ხელშეკრულება-",
    "chinese": "合同-",
    "japanese": "ファイル 番号-",
    "korean": "계약서-",
    "thai": "ที่เอกสาร-",
    "hindi": "क्षत्रिय-",
    "bengali": "চুক্তি-",
    "tamil": "கோப்பு-",
    "khmer": "កិច្ចសន្យា-",
    "burmese": "စာချုပ်-",
}
_RIGHT_TO_LEFT = {
    "arabic": ("العقد-", "العقد"),
    "persian": ("می\u200cخواهم ", "میخواهم"),
    "hebrew": ("תיק-", "תיק"),
}


def _number(tmp_path, prefix, style=None):
    source, output = tmp_path / "s.pdf", tmp_path / "o.pdf"

    with pikepdf.new() as pdf:
        pdf.add_blank_page(page_size=(595, 842))
        pdf.save(source)

    options = BatesOptions(BatesFormat(prefix), style or BatesStyle())
    PdfBatesPipeline().number(
        source, output, plan_numbers([1], options)[0], options
    )

    return output


def _text(path):
    document = QPdfDocument()
    document.load(str(path))

    try:
        return document.getAllText(0).text()
    finally:
        document.close()


def _fonts(path):
    with pikepdf.open(path) as pdf:
        return [
            str(font.BaseFont)
            for font in pdf.pages[0].obj.Resources.Font.values()
        ]


@pytest.mark.parametrize("prefix", _LEFT_TO_RIGHT.values(), ids=_LEFT_TO_RIGHT)
@pytest.mark.parametrize("bold", [False, True])
def test_number_can_be_searched_as_it_was_typed(tmp_path, prefix, bold):
    output = _number(tmp_path, prefix, BatesStyle(bold=bold))

    assert f"{prefix}000001" in _text(output)


@pytest.mark.parametrize(
    ("prefix", "word"), _RIGHT_TO_LEFT.values(), ids=_RIGHT_TO_LEFT
)
def test_right_to_left_number_keeps_words_and_digits(tmp_path, prefix, word):
    # QtPdf, görünmeyen ayırıcıyı bir harf kaydırarak okur.
    text = _text(_number(tmp_path, prefix)).replace("\u200c", "")

    assert word in text and "000001" in text


def test_arabic_letters_are_joined():
    """Birleşen harf, yalnız yazılandan başka bir biçimdir."""
    fonts = load_fonts(BatesFont.SANS, False)
    joined = {glyph.index for glyph in fonts.shape("ععع").glyphs}

    assert len(joined) == 3
    assert not joined & {glyph.index for glyph in fonts.shape("ع").glyphs}


def test_right_to_left_text_is_drawn_from_the_right():
    glyphs = load_fonts(BatesFont.SANS, False).shape("אב12").glyphs
    left_to_right = sorted(glyphs, key=lambda glyph: glyph.x)

    assert [glyph.text for glyph in left_to_right] == ["1", "2", "ב", "א"]


@pytest.mark.parametrize("family", BatesFont)
def test_plain_number_uses_only_the_chosen_font(tmp_path, family):
    fonts = _fonts(_number(tmp_path, "ÇĞİ-", BatesStyle(font=family)))

    assert len(fonts) == 1 and "Liberation" in fonts[0]


def test_only_needed_fallback_is_embedded(tmp_path):
    output = _number(tmp_path, "合同-")
    fonts = _fonts(output)

    assert len(fonts) == 2
    assert any("DroidSansFallback" in name for name in fonts)
    # Yedek yazı tipinin tamamı (yaklaşık 4 MB) çıktıya girmez.
    assert output.stat().st_size < 40_000


@pytest.mark.parametrize("prefix", ["😀-", "A\U0001d49c-", "\U00012000"])
def test_character_without_a_glyph_is_reported_not_dropped(tmp_path, prefix):
    fonts = load_fonts(BatesFont.SANS, False)
    missing = fonts.missing_characters(prefix)

    assert missing and missing in prefix

    with pytest.raises(BatesError) as error:
        _number(tmp_path, prefix)

    assert error.value.reason == BatesErrorReason.UNSUPPORTED_CHARACTER
    assert not (tmp_path / "o.pdf").exists()
