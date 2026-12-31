"""Seçilmeyen metnin hareketi, elle yazılmış beklenen satırla karşılaştırılır.

Courier'in her harfi aynı enlidir: satır metnindeki sütun, harfin yerini
belirler. Beklenen sayfa her harfi o sütuna ayrı ayrı yazar ve iki sayfa QtPdf
ile çizilip karşılaştırılır; düzenleme kodunun hiçbir kararı kullanılmaz."""

import numpy as np
import pytest
from editing_samples import (
    add_page,
    core_font,
    find,
    open_session,
    write_document,
)
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.domain.document.selection import TextSelection

SIZE = 10
STEP = 6
LEFT, BASE = 48, 700
SCALE = 4
LINE = slice((842 - BASE - 9) * SCALE, (842 - BASE + 4) * SCALE)
# Aynı sayfadaki başka komutlar: başka satır, aynı satırın sonu.
OTHERS = (
    b"BT /F1 10 Tf 1 0 0 1 48 680 Tm (Other line 12,50) Tj ET\n"
    b"BT /F1 10 Tf 1 0 0 1 480 700 Tm (Side) Tj ET\n"
)


def write(path, command):
    content = b"BT /F1 %d Tf 1 0 0 1 %d %d Tm %s ET\n" % (
        SIZE,
        LEFT,
        BASE,
        command,
    )

    return write_document(
        path, lambda pdf: add_page(pdf, content, OTHERS, F1=core_font("Courier"))
    )


def letter_by_letter(line):
    """Her harf kendi mutlak yerinde."""
    return b" ".join(
        b"1 0 0 1 %d %d Tm (%s) Tj" % (LEFT + STEP * column, BASE, letter.encode())
        for column, letter in enumerate(line)
        if letter != " "
    )


def picture(path):
    document = QPdfDocument()
    document.load(str(path))
    image = document.render(0, QSize(595 * SCALE, 842 * SCALE))
    document.close()
    image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)

    return (
        np.frombuffer(image.constBits(), np.uint8)
        .reshape(image.height(), image.width(), 4)
        .copy()
    )


def edited(tmp_path, command, selected, new, policy=FontPolicy.KEEP_ORIGINAL):
    source = write(tmp_path / "source.pdf", command)
    target = tmp_path / "edited.pdf"

    with open_session(source) as session:
        session.replace(find(session, selected), new, policy=policy)
        session.save_as(target)

    return target


SAMPLES = {
    # Doğal cümle, yeni metni izler.
    "sentence shorter": (
        b"(The quick brown fox) Tj",
        "quick", "red",
        "The red brown fox",
    ),
    "sentence longer": (
        b"(The quick brown fox) Tj",
        "quick", "careful",
        "The careful brown fox",
    ),
    "sentence with a number": (
        b"(In 2024 sales grew well) Tj",
        "In", "During",
        "During 2024 sales grew well",
    ),
    "sentence ending in a year": (
        b"(It was built in 1998.) Tj",
        "built", "made",
        "It was made in 1998.",
    ),
    "dots inside a sentence": (
        b"(Hello... world again) Tj",
        "Hello", "Hi",
        "Hi... world again",
    ),
    "dots between words": (
        b"(Wait here ... and see) Tj",
        "Wait", "Stay on",
        "Stay on here ... and see",
    ),
    "wide gap without a space letter": (
        b"[(The) -600 (quick) -600 (brown)] TJ",
        "quick", "red",
        "The red   brown",
    ),
    # Boşluklarla ayrılmış sütunlar.
    "two columns": (
        b"(Left cell      Right cell) Tj",
        "Left", "Old",
        "Old cell       Right cell",
    ),
    "two columns longer": (
        b"(Left cell      Right cell) Tj",
        "Left", "Center",
        "Center cell    Right cell",
    ),
    "two spaces are not a word space": (
        b"(Name  Amount) Tj",
        "Name", "Ad",
        "Ad    Amount",
    ),
    # Sayısal aralıkla ayrılmış değerler.
    "three values": (
        b"[(Alpha) -3000 (Beta) -3000 (Gamma)] TJ",
        "Alpha", "One",
        "One       Beta     Gamma",
    ),
    "middle value": (
        b"[(Alpha) -3000 (Beta) -3000 (Gamma)] TJ",
        "Beta", "Second",
        "Alpha     Second   Gamma",
    ),
    # Fatura satırı.
    "invoice row": (
        b"[(Keyboard) -4200 (2) -4200 (1.250,00)] TJ",
        "Keyboard", "Mouse",
        "Mouse          2       1.250,00",
    ),
    "invoice row with single spaces": (
        b"(Keyboard 2 1.250,00) Tj",
        "Keyboard", "Mouse",
        "Mouse    2 1.250,00",
    ),
    "invoice quantity": (
        b"[(Keyboard) -4200 (2) -4200 (1.250,00)] TJ",
        "2", "14",
        "Keyboard       14      1.250,00",
    ),
    # Sağa yaslı tutar.
    "right aligned amount": (
        b"[(Total) -12000 (125,00 TL)] TJ",
        "Total", "Sum",
        "Sum                      125,00 TL",
    ),
    "amount after one space": (
        b"(Total 125,00 TL) Tj",
        "Total", "Sum",
        "Sum   125,00 TL",
    ),
    # Başlık ve ondan bağımsız tarih.
    "heading and date": (
        b"(Report 12.03.2026) Tj",
        "Report", "Memo",
        "Memo   12.03.2026",
    ),
    "form label": (
        b"(Name: John Smith) Tj",
        "Name", "Ad",
        "Ad:   John Smith",
    ),
    "form value": (
        b"(Name: John Phone: 555) Tj",
        "John", "Al",
        "Name: Al   Phone: 555",
    ),
    "contents line": (
        b"(Summary ........ 14) Tj",
        "Summary", "Intro",
        "Intro   ........ 14",
    ),
    "contents line with three dots": (
        b"(Summary ... 14) Tj",
        "Summary", "Intro",
        "Intro   ... 14",
    ),
    "measured weight": (
        b"(Cargo weight 12 kg) Tj",
        "Cargo", "Box",
        "Box   weight 12 kg",
    ),
    "measured energy": (
        b"(Meter reading 45 kWh) Tj",
        "Meter", "Gas",
        "Gas   reading 45 kWh",
    ),
    # Kelimenin içi ve kelime silme.
    "letter inside a word": (
        b"(The colour is grey here) Tj",
        "colour", "color",
        "The color is grey here",
    ),
    "word part before a column": (
        b"(Colour        Price) Tj",
        "Colou", "Colo",
        "Color         Price",
    ),
    "deleted word": (
        b"(One two three four) Tj",
        "two", "",
        "One  three four",
    ),
    "deleted cell": (
        b"[(Alpha) -3000 (Beta) -3000 (Gamma)] TJ",
        "Beta", "",
        "Alpha              Gamma",
    ),
}


@pytest.mark.parametrize(
    ("command", "selected", "new", "expected"),
    SAMPLES.values(),
    ids=SAMPLES,
)
def test_every_letter_is_exactly_where_expected(
    tmp_path, command, selected, new, expected
):
    result = edited(tmp_path, command, selected, new)
    wanted = write(tmp_path / "wanted.pdf", letter_by_letter(expected))

    assert (picture(result) == picture(wanted)).all()


def test_a_word_is_deleted_together_with_its_space(tmp_path):
    source = write(tmp_path / "source.pdf", b"(One two three four) Tj")

    with open_session(source) as session:
        glyphs = session.page(0).content.glyphs
        selection = TextSelection(glyphs[len("One ") : len("One two ")])
        session.delete(selection)
        session.save_as(tmp_path / "edited.pdf")

    wanted = write(
        tmp_path / "wanted.pdf", letter_by_letter("One three four")
    )

    assert (picture(tmp_path / "edited.pdf") == picture(wanted)).all()


@pytest.mark.parametrize(
    ("command", "selected", "new"),
    [
        # Yer kalmayınca değer kaydırılmaz; düzenleme yapılmaz.
        (b"[(Alpha) -3000 (Beta)] TJ", "Alpha", "Alphabetical"),
        (b"(Keyboard 2 1.250,00) Tj", "Keyboard", "Keyboards"),
        (b"(Name: John Smith) Tj", "Name", "Surname"),
        (b"(Report 12.03.2026) Tj", "Report", "Reports"),
    ],
    ids=["column", "invoice", "label", "date"],
)
def test_a_value_is_never_pushed_aside(tmp_path, command, selected, new):
    with pytest.raises(EditRefusedError) as refused:
        edited(tmp_path, command, selected, new)

    assert refused.value.reasons <= {
        EditRefusalReason.TEXT_OVERLAP,
        EditRefusalReason.WORDS_MERGED,
    }


@pytest.mark.parametrize(
    ("command", "fixed"),
    [
        (b"[(sehir) -6000 (Tutar) -3000 (125,00)] TJ", "               Tutar     125,00"),
        (b"(sehir 125,00) Tj", "      125,00"),
    ],
    ids=["columns", "row"],
)
def test_values_stay_when_the_font_changes(tmp_path, command, fixed):
    result = picture(
        edited(tmp_path, command, "sehir", "şeh", FontPolicy.ALLOW_SUBSTITUTE)
    )
    wanted = picture(write(tmp_path / "wanted.pdf", letter_by_letter(fixed)))
    # Yeni metin yalnızca eski metnin sütunlarındadır.
    written = slice(LEFT * SCALE, (LEFT + 5 * STEP) * SCALE)
    assert (result[LINE, written] != wanted[LINE, written]).any()
    result[LINE, written] = wanted[LINE, written]

    assert (result == wanted).all()


@pytest.mark.parametrize(
    ("font", "size", "command", "selected"),
    [
        ("Times-Roman", 12, b"(mm delta window:) Tj", "delta"),
        ("Courier", 11, b"(river alpha window:) Tj", "alpha"),
        ("Courier", 11, b"[(total gamma) -2500 (people report)] TJ", "gamma"),
        # Kısaltmanın noktası cümle bitirmez; sonrası ayrı bir sütundur.
        ("Times-Roman", 12, b"(Invoice No.  Item name) Tj", "Invoice"),
    ],
)
def test_a_held_letter_drawn_slightly_differently_is_not_a_change(
    tmp_path, font, size, command, selected
):
    """Harf yerinde kalır, ama çizim onu bir pikselin kesri kadar yana
    yuvarlar."""
    content = b"BT /F1 %d Tf 1 0 0 1 60 700 Tm %s ET\n" % (size, command)
    source = write_document(
        tmp_path / "source.pdf",
        lambda pdf: add_page(pdf, content, F1=core_font(font)),
    )

    with open_session(source) as session:
        last = session.page(0).content.glyphs[-1].origin
        session.replace(find(session, selected), "x")
        moved = session.page(0).content.glyphs[-1].origin

    assert (moved.x, moved.y) == pytest.approx((last.x, last.y), abs=0.001)


def test_a_barely_visible_movement_is_not_mistaken_for_a_change(tmp_path):
    """Harf çifti ayarının silinmesi devam metnini binde dokuz punto
    kaydırır; bu, çizimde bir piksel sınırını geçmeye yeter."""
    target = edited(
        tmp_path,
        b"[(qu) 0.9 (ick brown foxes jump over the lazy dogs)] TJ",
        "quick",
        "quite",
    )

    with open_session(target) as session:
        assert find(session, "quite brown foxes jump over the lazy dogs")
