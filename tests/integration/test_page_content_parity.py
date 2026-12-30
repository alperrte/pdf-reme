"""Araştırma deneylerinin (POC-01, POC-02) soruları üretim okuyucusuna
sorulur. Beklenen yerler elle hesaplanır; ayrıca QtPdf'in bulduğu harfler ve
çizdiği piksellerle karşılaştırılır."""

import pikepdf
import pytest
from page_content_samples import (
    add_form,
    add_image,
    issue_counts,
    open_document,
    texts,
    write_page,
)
from pikepdf import Array, Dictionary, Name
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.bates.options import BatesFont
from pdf_reme.domain.document.geometry import Point
from pdf_reme.domain.document.page_content import ContentIssueKind
from pdf_reme.infrastructure.pdf.bates.font import glyph_texts, load_fonts
from pdf_reme.infrastructure.pdf.content.page_content_reader import (
    read_page_content,
    read_source_bytes,
)

A4 = (595, 842)
# QtPdf harf kutularını tam noktaya yuvarlar.
ROUNDING = 1.5
TURKISH = "Çığ tekrar İş"
# Helvetica'nın Adobe ölçüleri, 1000 birimde.
HELVETICA = {"t": 278, "e": 556, "k": 500, "r": 333, "a": 556}


@pytest.fixture
def path(tmp_path):
    return tmp_path / "belge.pdf"


def _standard_font(name):
    return Dictionary(
        Type=Name.Font,
        Subtype=Name.Type1,
        BaseFont=Name(name),
        Encoding=Name.WinAnsiEncoding,
    )


def _qt_characters(path):
    """QtPdf'in boşluk olmayan harfleri ve orta noktaları (y yukarı)."""
    document = QPdfDocument(None)
    assert document.load(str(path)) == QPdfDocument.Error.None_
    height = document.pagePointSize(0).height()
    found = []

    for index in range(document.getAllText(0).endIndex()):
        selection = document.getSelectionAtIndex(0, index, 1)

        if selection.text().strip():
            center = selection.boundingRectangle().center()
            found.append(
                (selection.text(), Point(center.x(), height - center.y()))
            )

    return found


def _assert_same_as_qt(path, content):
    """Bire bir eşleşme: iki listede de fazladan harf kalmaz. QtPdf de
    `to_display` gibi UserUnit ölçeğini uygulamaz."""
    waiting = _qt_characters(path)
    display = content.geometry.to_display
    glyphs = [glyph for glyph in content.glyphs if glyph.text != " "]

    assert len(glyphs) == len(waiting)

    for glyph in glyphs:
        box = glyph.quad.transformed(display).bounds
        same = [
            item
            for item in waiting
            if item[0] == glyph.text
            and box.left - ROUNDING <= item[1].x <= box.right + ROUNDING
            and box.bottom - ROUNDING <= item[1].y <= box.top + ROUNDING
        ]

        assert same, glyph.text
        waiting.remove(same[0])


# POC-01: içerik akışları, işleçler ve kaynak baytları


def _write_operators(path):
    def change(pdf):
        fonts = pdf.pages[0].obj.Resources.Font
        fonts.F1 = _standard_font("/Helvetica")
        fonts.F2 = _standard_font("/Times-Bold")
        add_image(pdf, "/Im1")
        add_form(
            pdf,
            "/Fm1",
            b"BT /F1 12 Tf 0 0 Td (form metni) Tj ET",
            **{
                "/BBox": Array([0, -10, 200, 20]),
                "/Matrix": Array([1, 0, 0, 1, 50, 400]),
                "/Resources": Dictionary(
                    Font=Dictionary(F1=_standard_font("/Helvetica"))
                ),
            },
        )

    return write_page(
        path,
        b"q 1 0 0 1 50 0 cm BT /F1 14 Tf 1 0 0 1 0 780 Tm (Tj satiri) Tj "
        b"0 -20 TD (TD satiri) Tj T* [(T) 80 (J) -300 (dizisi)] TJ "
        b"(kesme) ' 2 1 (cift tirnak) \" 0 Tw 0 Tc "
        b"3 Tc 0 -20 Td (aralikli) Tj 0 Tc "
        b"0 -20 Td 10 Tw (kelime arasi genis) Tj 0 Tw ",
        b"0 -20 Td 150 Tz (genis) Tj 100 Tz "
        b"0 -20 Td (us) Tj 5 Ts (2) Tj 0 Ts "
        b"0 -20 Td 1 Tr (kontur) Tj 0 Tr "
        b"/F2 22 Tf 0 -30 Td (buyuk) Tj /F1 8 Tf ( kucuk) Tj ET Q "
        b"q 50 0 0 50 400 700 cm /Im1 Do Q /Fm1 Do 1 2 XX",
        change=change,
    )


OPERATOR_TEXTS = [
    ("Tj satiri", b"(Tj satiri) Tj"),
    ("TD satiri", b"(TD satiri) Tj"),
    ("TJdizisi", b"[(T) 80 (J) -300 (dizisi)] TJ"),
    ("kesme", b"(kesme) '"),
    ("cift tirnak", b'2 1 (cift tirnak) "'),
    ("aralikli", b"(aralikli) Tj"),
    ("kelime arasi genis", b"(kelime arasi genis) Tj"),
    ("genis", b"(genis) Tj"),
    ("us", b"(us) Tj"),
    ("2", b"(2) Tj"),
    ("kontur", b"(kontur) Tj"),
    ("buyuk", b"(buyuk) Tj"),
    (" kucuk", b"( kucuk) Tj"),
    ("form metni", b"(form metni) Tj"),
]


def test_every_text_operator_leads_back_to_its_own_bytes(path):
    _write_operators(path)

    with open_document(path) as document:
        content = read_page_content(document, document.page_reference(0))
        by_command = {}

        for glyph in content.glyphs:
            by_command.setdefault(glyph.source, []).append(glyph.text)

        shown = [
            (
                "".join(written),
                b"".join(read_source_bytes(document, content, source)),
            )
            for source, written in by_command.items()
        ]

    assert shown == OPERATOR_TEXTS
    assert not content.unresolved_text
    assert issue_counts(content) == {ContentIssueKind.UNKNOWN_OPERATOR: 1}
    assert len(content.images) == len(content.forms) == 1
    # "genis" ve sonrası ikinci akıştadır; formun kendi içeriği vardır.
    assert [
        (source.span.start.stream, bool(source.form_path))
        for source in by_command
    ] == [(0, False)] * 7 + [(1, False)] * 6 + [(0, True)]


def test_operator_page_matches_the_characters_qt_finds(path):
    _write_operators(path)

    with open_document(path) as document:
        content = read_page_content(document, document.page_reference(0))

    _assert_same_as_qt(path, content)


# POC-02: sayfa geometrisi ve tekrarlanan sözcükler


def _embed(pdf, text):
    """Uygulamanın Bates için kullandığı, bu okuyucudan bağımsız gömme."""
    stack = load_fonts(BatesFont.SANS, False)
    run = stack.shape(text)
    ((font, characters),) = glyph_texts(run).items()
    codes = b"".join(b"%04X" % glyph.index for glyph in run.glyphs)

    return font.embed(pdf, characters), b"<%s>" % codes


def _write_geometry(path, **entries):
    with pikepdf.new() as pdf:
        font, codes = _embed(pdf, TURKISH)
        page = pdf.add_blank_page(page_size=A4).obj
        page.Resources = Dictionary(
            Font=Dictionary(F1=_standard_font("/Helvetica"), F2=font)
        )
        page.Contents = pdf.make_stream(
            b"BT /F1 16 Tf 120 700 Td (tekrar kelime tekrar) Tj "
            b"0 -30 Td [(te) -40 (kr) 60 (ar)] TJ "
            b"0 -30 Td 4 Tc (tekrar) Tj 0 Tc "
            b"0 -40 Td /F1 30 Tf (tekrar) Tj /F1 9 Tf 0 -30 Td (tekrar) Tj "
            b"0 -30 Td /F2 16 Tf " + codes + b" Tj "
            b"/F1 16 Tf 0.866 0.5 -0.5 0.866 300 400 Tm (egik tekrar) Tj ET"
        )

        for key, value in entries.items():
            page[f"/{key}"] = value

        pdf.save(path)

    return path


CROP = Array([50, 100, 560, 800])
# Değişiklik, ekrandaki sayfa boyu ve kullanıcı uzayındaki (120, 700)
# noktasının ekrandaki yeri; y yukarı artar, dönüş saat yönündedir.
GEOMETRIES = {
    "plain": ({}, (595, 842), (120, 700)),
    "crop": ({"CropBox": CROP}, (510, 700), (70, 600)),
    "90": ({"Rotate": 90}, (842, 595), (700, 595 - 120)),
    "180": ({"Rotate": 180}, (595, 842), (595 - 120, 842 - 700)),
    "270": ({"Rotate": 270}, (842, 595), (842 - 700, 120)),
    "270 crop": (
        {"Rotate": 270, "CropBox": CROP},
        (700, 510),
        (800 - 700, 120 - 50),
    ),
    "user unit": ({"UserUnit": 2}, (595, 842), (120, 700)),
}


@pytest.fixture(params=GEOMETRIES.values(), ids=GEOMETRIES)
def geometry(path, request):
    entries, size, first = request.param
    _write_geometry(path, **entries)

    with open_document(path) as document:
        content = read_page_content(document, document.page_reference(0))

    return content, size, first


def test_known_letters_are_where_the_metrics_put_them(geometry):
    content, size, first = geometry
    position = 120.0

    assert content.is_complete
    assert content.geometry.display_size == pytest.approx(size)
    start = content.geometry.to_display.apply(content.glyphs[0].origin)
    assert (start.x, start.y) == pytest.approx(first)

    for glyph in content.glyphs[:6]:
        assert (glyph.origin.x, glyph.origin.y) == pytest.approx((position, 700))
        position += HELVETICA[glyph.text] * 16 / 1000


def test_every_letter_matches_the_one_qt_finds(path, geometry):
    content, _, _ = geometry

    assert sum(glyph.text != " " for glyph in content.glyphs) == 63
    _assert_same_as_qt(path, content)


def test_ink_is_only_where_letters_are(path, geometry):
    """Çizilen sayfa: her harfin alanında mürekkep vardır, alanların dışında
    yoktur."""
    content, size, _ = geometry
    width, height = (round(2 * edge) for edge in size)
    document = QPdfDocument(None)
    assert document.load(str(path)) == QPdfDocument.Error.None_
    page = QImage(width, height, QImage.Format.Format_RGB32)
    page.fill(0xFFFFFFFF)
    drawn = document.render(0, QSize(width, height))
    assert not drawn.isNull()
    gray = drawn.convertToFormat(QImage.Format.Format_ARGB32)
    # Arka plan saydamdır; mürekkep saydam olmayan koyu pikseldir.
    ink = {
        (x, y)
        for y in range(height)
        for x in range(width)
        if gray.pixel(x, y) >> 24 > 128 and gray.pixel(x, y) & 0xFF < 128
    }
    to_image = content.geometry.to_image(width, height)
    unexplained = set(ink)

    assert len(ink) > 1000

    for glyph in content.glyphs:
        box = glyph.quad.transformed(to_image).bounds
        # Kenar yumuşatma ve alana tam sığmayan uçlar için iki piksel.
        inside = {
            (x, y)
            for x in range(int(box.left) - 2, int(box.right) + 3)
            for y in range(int(box.bottom) - 2, int(box.top) + 3)
        }
        assert ink & inside or glyph.text == " "
        unexplained -= inside

    assert not unexplained


def test_repeated_word_has_a_separate_source_each_time(path):
    _write_geometry(path)

    with open_document(path) as document:
        content = read_page_content(document, document.page_reference(0))
        written = texts(content)
        starts = [
            index
            for index in range(len(written))
            if written.startswith("tekrar", index)
        ]
        words = [content.glyphs[start : start + 6] for start in starts]
        places = [
            tuple((glyph.source, glyph.element, glyph.offset) for glyph in word)
            for word in words
        ]
        commands = [
            b"".join(read_source_bytes(document, content, word[0].source))
            for word in words
        ]

    assert len(words) == 8
    assert len(set(places)) == 8
    # İlk iki sözcük aynı komuttadır; onları kodun yeri ayırır.
    assert places[0][0][0] == places[1][0][0]
    assert [word[0].offset for word in words[:3]] == [0, 14, 0]
    assert commands[:3] == [
        *[b"(tekrar kelime tekrar) Tj"] * 2,
        b"[(te) -40 (kr) 60 (ar)] TJ",
    ]
    assert [(glyph.element, glyph.offset) for glyph in words[2]] == [
        *((0, 0), (0, 1)),
        *((2, 0), (2, 1)),
        *((4, 0), (4, 1)),
    ]
    # Gömülü fontta her kod iki bayttır: "Çığ " dört harftir.
    assert [glyph.offset for glyph in words[6]] == [8, 10, 12, 14, 16, 18]
