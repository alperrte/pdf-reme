"""Yeni içeriğin çevresi: komşu metne, çizime veya kenara değen, kısmen
örtülen ya da kırpılan hiçbir sonuç yayınlanmamalı."""

import numpy as np
import pikepdf
import pytest
from decision_matrix import GROUNDS, NEW, OBSTACLES, Case, decide, obstacle_case
from editing_poc import collision, fixtures
from editing_poc.checks import OutputMismatch
from editing_poc.editing import EditRefused, replace_text
from editing_poc.engines import qt_text
from editing_poc.reader import read_page
from editing_poc.workflow import edit_image, edit_text
from pikepdf import Array, Dictionary, Name


@pytest.fixture
def output(tmp_path):
    return tmp_path / "output.pdf"


def page_file(tmp_path, content, prepare=None):
    """`prepare(pdf, page)` sayfaya ek yapılar koyar."""

    def document(pdf):
        page = fixtures.add_page(
            pdf,
            content,
            Font=Dictionary(F1=fixtures.core_font()),
            XObject=Dictionary(Im1=fixtures.checker_image(pdf, (0, 0, 0))),
        )

        if prepare:
            prepare(pdf, page)

    return fixtures.build(tmp_path / "source.pdf", document)


@pytest.mark.parametrize("new", ["long", "substitute"])
@pytest.mark.parametrize("kind", OBSTACLES)
def test_longer_text_stops_at_every_obstacle(kind, new):
    hit = obstacle_case(kind, NEW[new], -0.35, page=90, angle=30)
    clear = obstacle_case(kind, NEW[new], 0.4, page=270, angle=30)

    assert decide(hit)
    assert decide(clear) == ""


@pytest.mark.parametrize("new", ["short", "same"])
@pytest.mark.parametrize("kind", OBSTACLES)
def test_text_that_does_not_grow_is_accepted(kind, new):
    assert decide(obstacle_case(kind, NEW[new], 0.4)) == ""


@pytest.mark.parametrize("kind", ["row_color", "cell", "underline", "lines_around"])
def test_content_that_was_already_there_is_not_an_obstacle(kind):
    text = b"0 g BT /F1 20 Tf 150 420 Td (Hesap) Tj ET"

    assert decide(Case(kind, NEW["substitute"], GROUNDS[kind] + text, True)) == ""


@pytest.mark.parametrize(
    ("content", "old", "new", "problem"),
    [
        # Aynı satırın ayrı işlemle yazılmış sonraki kelimesi.
        (
            b"BT /F1 20 Tf 72 700 Td (Ali) Tj 26.7 0 Td (Veli) Tj ET",
            "Ali", "Alim", "başka bir metne",
        ),
        # Harfler üst üste binmez ama iki kelime tek kelime gibi okunur.
        (
            b"BT /F1 20 Tf 72 700 Td (Ali) Tj 41 0 Td (Veli) Tj ET",
            "Ali", "Alim", "sonraki kelimeyle",
        ),
        # Harf aralığı TJ ile verilmiş metin.
        (
            b"BT /F1 20 Tf 72 700 Td [(A) -40 (l) 30 (i)] TJ 40 0 Td (Veli) Tj ET",
            "Ali", "Alicem", "başka bir metne",
        ),
        # Komşu daha küçük ve başka taban çizgisinde.
        (
            b"BT /F1 20 Tf 72 700 Td (Ali) Tj /F1 9 Tf 30 6 Td (dipnot) Tj ET",
            "Ali", "Alicem", "başka bir metne",
        ),
        # Üst satırın kuyruklu harfleri zaten değecek kadar yakın.
        (
            b"BT /F1 20 Tf 72 700 Td (acil) Tj 0 13 Td (    ggggg) Tj ET",
            "acil", "acil BILDIRIM", "başka bir metne",
        ),
    ],
    ids=["touches", "crowded", "spaced", "smaller", "line_above"],
)
def test_new_text_does_not_run_into_other_text(
    tmp_path, output, content, old, new, problem
):
    with pytest.raises(OutputMismatch, match=problem):
        edit_text(page_file(tmp_path, content), output, 0, old, new)

    assert not output.exists()


OVERLAPPING = b"BT /F1 20 Tf 72 700 Td (Kalem) Tj 53.5 0 Td (Defter) Tj ET"


def test_overlap_that_was_already_there_may_stay_but_not_grow(tmp_path, output):
    source = page_file(tmp_path, OVERLAPPING)

    with pytest.raises(OutputMismatch, match="başka bir metne"):
        edit_text(source, output, 0, "Kalem", "Kalemler")

    edit_text(source, output, 0, "Kalem", "Kale")
    assert "Kale" in qt_text(output, 0)


def test_word_after_the_edit_is_not_torn_apart(tmp_path, output):
    """"kitap" iki işlemde yazılmış; kısalan metin yalnızca ilk yarıyı çeker."""
    source = page_file(
        tmp_path, b"BT /F1 20 Tf 72 700 Td (Kalem ki) Tj (tap) Tj ET"
    )

    with pytest.raises(OutputMismatch, match="ikiye bölünüyor"):
        edit_text(source, output, 0, "Kalem", "Kal")

    edit_text(source, output, 0, "Kalem", "Kelam")
    assert "Kelam kitap" in qt_text(output, 0)


@pytest.mark.parametrize(
    "parts, old, new",
    [
        ((b"inter", b"national"), "inter", "in"),
        ((b"na", b"tio", b"nal"), "tio", ""),
    ],
)
def test_rest_of_the_selected_word_is_not_left_behind(
    tmp_path, output, parts, old, new
):
    content = b" ".join(b"(%s) Tj" % part for part in parts)
    source = page_file(tmp_path, b"BT /F1 20 Tf 72 700 Td %s ET" % content)

    with pytest.raises(OutputMismatch, match="ikiye bölünüyor"):
        edit_text(source, output, 0, old, new)

    edit_text(source, output, 0, old, old[::-1])


def test_beginning_of_a_word_may_be_deleted(tmp_path, output):
    source = page_file(
        tmp_path, b"BT /F1 20 Tf 72 700 Td (inter) Tj (national) Tj ET"
    )
    edit_text(source, output, 0, "inter", "")

    assert qt_text(output, 0).strip() == "national"


@pytest.mark.parametrize("gap", [4.5, 7, 10])
def test_large_words_keep_the_space_between_them(tmp_path, output, gap):
    """Boşluk yazı boyutuna göre ölçülür. "Ab" 72 puntoda 88 punto sürer."""
    source = page_file(
        tmp_path,
        b"BT /F1 72 Tf 72 600 Td (A) Tj %.2f 0 Td (son) Tj ET"
        % (72 * 1.223 + gap),
    )

    with pytest.raises(OutputMismatch, match="kelimeyle birleşiyor"):
        edit_text(source, output, 0, "A", "Ab")


@pytest.mark.parametrize("angle", [0, 90])
@pytest.mark.parametrize(
    "old, new, line",
    [
        # Büyük harflerin içinden, kuyrukların üstünden ve iki harfin
        # arasından geçen çizgi; eski metin hiçbirine değmiyordu.
        ("some", "TEHT", b"60 712.5 m 300 712.5 l"),
        ("mmmm", "gypq", b"60 697 m 300 697 l"),
        ("ab", "abHHHH", b"123.7 690 m 123.7 720 l"),
        ("Total", "Total 12 345", b"142 690 m 142 720 l"),
    ],
    ids=["capitals", "descenders", "letters", "space"],
)
def test_new_text_does_not_cross_a_line(
    tmp_path, output, old, new, line, angle
):
    def rotate(_pdf, page):
        page.obj.Rotate = angle

    source = page_file(
        tmp_path,
        b"0.5 w %s S BT /F1 20 Tf 72 700 Td (%s) Tj ET"
        % (line, old.encode()),
        rotate,
    )

    with pytest.raises(OutputMismatch, match="başka bir çizime"):
        edit_text(source, output, 0, old, new)


def test_underlined_text_with_tails_can_still_be_edited(tmp_path, output):
    """Eski metin de alt çizgiye değiyordu."""
    source = page_file(
        tmp_path,
        b"0.5 w 72 697 m 112 697 l S BT /F1 20 Tf 72 700 Td (page) Tj ET",
    )
    edit_text(source, output, 0, "page", "gypq")


@pytest.mark.parametrize("size", [2, 3.5])
def test_text_too_small_to_measure_is_refused(tmp_path, output, size):
    source = page_file(
        tmp_path, b"BT /F1 %.1f Tf 72 700 Td (ab) Tj ET" % size
    )

    with pytest.raises(OutputMismatch, match="küçük"):
        edit_text(source, output, 0, "ab", "ba")


def test_small_text_under_the_new_text_is_not_overlooked(tmp_path, output):
    source = page_file(
        tmp_path,
        b"BT /F1 20 Tf 72 700 Td (ab) Tj /F1 2 Tf 40 5 Td (dipnot) Tj ET",
    )

    with pytest.raises(OutputMismatch, match="küçük"):
        edit_text(source, output, 0, "ab", "abHHHH")


@pytest.mark.parametrize("change", ["delete", "move", "replace"])
def test_caption_does_not_vanish_with_its_picture(tmp_path, output, change):
    """Koyu görselin üstündeki beyaz yazı."""

    def plain(pdf, level):
        return pdf.make_stream(
            bytes([level]),
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=1,
            Height=1,
            ColorSpace=Name.DeviceGray,
            BitsPerComponent=8,
        )

    def prepare(pdf, page):
        page.obj.Resources.XObject = Dictionary(Im1=plain(pdf, 0))

    changes = {
        "delete": {},
        "move": {"move": (1, 0, 0, 1, 0, -200)},
        "replace": {"image": lambda pdf: plain(pdf, 255)},
    }
    # Beyaz görselin kendisi görünsün diye o durumda sayfa gridir.
    paper = b"0.5 g 0 0 612 792 re f " if change == "replace" else b""
    source = page_file(
        tmp_path,
        paper + b"q 120 0 0 40 72 690 cm /Im1 Do Q "
        b"1 g BT /F1 20 Tf 82 700 Td (YAZI) Tj ET",
        prepare,
    )

    with pytest.raises(OutputMismatch, match="görünmez oluyor"):
        edit_image(source, output, 0, 0, **changes[change])


_GRAY = b"0.8 g 0 0 612 792 re f "


@pytest.mark.parametrize("new", ["", "Har", "Yol"])
@pytest.mark.parametrize(
    "paint, shift",
    [
        ((_GRAY + b"1 g 1 G 1 j 1.5 w ", b"B "), 0),
        ((b"1 0 0 RG 0.3 w ", b"S "), 0),
        ((b"0.7 g ", b"f "), 1),
    ],
    ids=["halo", "outline", "shadow"],
)
def test_drawn_trace_of_the_old_text_is_not_left_behind(
    tmp_path, output, paint, shift, new
):
    """Haritalardaki beyaz gölge gibi: metin değişse de eskisi okunur."""
    before, after = paint
    outline = fixtures.text_outline("Harita", 14, 72 + shift, 700 - shift)

    def prepare(pdf, page):
        page.obj.Resources.Font = Dictionary(F1=fixtures.truetype_font(pdf))

    source = page_file(
        tmp_path,
        before
        + outline
        + after
        + b"0 g BT /F1 14 Tf 72 700 Td (Harita) Tj "
        + b"0 -100 Td (Baska) Tj ET",
        prepare,
    )

    with pytest.raises(OutputMismatch, match="gölgesi"):
        edit_text(source, output, 0, "Harita", new)

    edit_text(source, output, 0, "Baska", "Yeni")


def test_only_one_of_two_stacked_copies_is_not_edited(tmp_path):
    """Gölge veya kalınlık için iki kez yazılmış metin. Harfler iç içe
    okunduğundan kelime bulunamaz; harf harf seçilse de değiştirilmez."""
    source = page_file(
        tmp_path,
        b"BT /F1 20 Tf 0.6 g 73 699 Td (Toplam) Tj 0 g -1 1 Td (Toplam ) Tj ET",
    )

    with pikepdf.open(source) as pdf:
        content = read_page(pdf, 0)
        selection = content.glyphs[: len("Toplam")]

        with pytest.raises(EditRefused, match="duplicated_text"):
            replace_text(pdf, content, selection, "Ara")


def test_outlined_letters_are_refused(tmp_path, output):
    source = page_file(tmp_path, b"BT /F1 20 Tf 1 Tr 72 700 Td (Toplam) Tj ET")

    with pytest.raises(EditRefused, match="outlined_text"):
        edit_text(source, output, 0, "Toplam", "Ara")


@pytest.mark.parametrize(
    "cover",
    [
        # Son harfin köşesi, orta şerit ve bütün harflerin alt uçları.
        b"1 g 122 700 6 5 re f",
        b"1 g 72 705 90 1.5 re f",
        b"1 g 60 690 120 10.8 re f",
        # Yazıya yakın bir renk.
        b"0.1 g 122 700 6 5 re f",
    ],
    ids=["corner", "strip", "feet", "dark"],
)
def test_partly_covered_new_text_is_not_published(tmp_path, output, cover):
    """Eski metin örtünün dışındaydı ya da zaten örtülüydü."""
    source = page_file(
        tmp_path, b"BT /F1 20 Tf 72 700 Td (Ali) Tj ET " + cover
    )

    with pytest.raises(OutputMismatch, match="görün|çizime"):
        edit_text(source, output, 0, "Ali", "Alisan")

    assert not output.exists()


@pytest.mark.parametrize("moved, is_published", [(1, True), (2, False)])
def test_letters_may_be_drawn_one_pixel_away(
    tmp_path, output, monkeypatch, moved, is_published
):
    """QtPdf aynı harfi iki çizimde komşu piksellere yuvarlayabilir."""
    real = collision.glyph_ink
    monkeypatch.setattr(
        collision,
        "glyph_ink",
        lambda *args: [np.roll(ink, moved, axis=1) for ink in real(*args)],
    )
    source = page_file(tmp_path, b"BT /F1 12 Tf 72 700 Td (Hesap) Tj ET")

    if is_published:
        edit_text(source, output, 0, "Hesap", "Bakiye")
    else:
        with pytest.raises(OutputMismatch, match="görünmüyor"):
            edit_text(source, output, 0, "Hesap", "Bakiye")

    assert output.exists() == is_published


def test_trimmed_tails_are_not_taken_for_moved_letters(tmp_path, output):
    """Kırpma, yalnızca yeni metindeki kuyrukların ucunu keser."""
    source = page_file(
        tmp_path,
        b"q 0 698.3 600 100 re W n BT /F1 12 Tf 72 700 Td (Hesa) Tj ET Q",
    )

    with pytest.raises(OutputMismatch, match="görünmüyor"):
        edit_text(source, output, 0, "Hesa", "Hesap")

    edit_text(source, output, 0, "Hesa", "Hesab")


def test_new_text_in_the_color_of_the_ground_is_not_published(tmp_path, output):
    """Beyaz yazı, koyu kutunun dışına taşınca kaybolur."""
    source = page_file(
        tmp_path,
        b"0.1 g 70 690 50 30 re f 1 g BT /F1 20 Tf 74 700 Td (Ali) Tj ET",
    )

    with pytest.raises(OutputMismatch):
        edit_text(source, output, 0, "Ali", "Ali Veli")

    edit_text(source, output, 0, "Ali", "Ayl")


# QtPdf form alanını çizmez; görünümü yazılmamış notu görüntüleyici çizer.
@pytest.mark.parametrize("kind", [Name.Widget, Name.FreeText])
def test_moved_image_may_not_cover_text_or_slip_under_a_note(
    tmp_path, output, kind
):
    def note(pdf, page):
        annotation = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot, Subtype=kind, Rect=Array([400, 100, 500, 150])
            )
        )
        page.obj.Annots = Array([annotation])

        if kind == Name.Widget:
            pdf.Root.AcroForm = Dictionary(Fields=Array([annotation]))

    source = page_file(
        tmp_path,
        b"BT /F1 20 Tf 300 700 Td (Onemli) Tj ET "
        b"q 60 0 0 60 100 400 cm /Im1 Do Q",
        note,
    )

    for move, problem in (
        ((1, 0, 0, 1, 220, 280), "görsel metne değiyor"),
        ((1, 0, 0, 1, 320, -290), "ek açıklama"),
    ):
        with pytest.raises(OutputMismatch, match=problem):
            edit_image(source, output, 0, 0, move=move)

        assert not output.exists()

    edit_image(source, output, 0, 0, move=(1, 0, 0, 1, 220, 100))
