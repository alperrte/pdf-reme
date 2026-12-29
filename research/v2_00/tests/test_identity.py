"""Doğru yerin doğru metni: aynı kelimenin hangi geçişi değişti, belgenin
metin için söylediği başka bir şey eskisinde kaldı mı?"""

import math

import pikepdf
import pytest
from editing_poc import fixtures
from editing_poc.checks import OutputMismatch, check_text_edit
from editing_poc.editing import EditRefused, replace_text, save_edited
from editing_poc.engines import pypdf_text, qt_text
from editing_poc.layout import find_text
from editing_poc.matrices import apply
from editing_poc.reader import read_page
from editing_poc.workflow import edit_text
from pikepdf import Array, Dictionary, Name, String

from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

WORD = "Kod"
ANGLES = [0, 90, 180, 270]
# İçerik akışındaki sıra; ekrandaki sıra hiçbir açıda bununla aynı değildir.
PLACES = [(400, 200), (100, 650), (400, 650), (100, 200)]


@pytest.fixture
def output(tmp_path):
    return tmp_path / "output.pdf"


def rotated(tmp_path, angle, is_upright):
    """`is_upright`: metin, sayfa döndürüldüğünde ekranda düz durur."""

    def document(pdf):
        turn = math.radians(angle if is_upright else 0)
        cos, sin = round(math.cos(turn)), round(math.sin(turn))
        shows = b" ".join(
            b"%d %d %d %d %d %d Tm (%s) Tj"
            % (cos, sin, -sin, cos, *place, WORD.encode())
            for place in PLACES
        )
        page = fixtures.add_page(
            pdf,
            b"BT /F1 20 Tf " + shows + b" ET",
            Font=Dictionary(F1=fixtures.core_font()),
        )
        page.obj.Rotate = angle

    return fixtures.build(tmp_path / "source.pdf", document)


def content_of(path):
    with pikepdf.open(path) as pdf:
        return read_page(pdf, 0)


def centers(content, text):
    """Ekrandaki sırayla her geçişin ortası (punto, sol alttan)."""
    found = []

    for match in find_text(content.glyphs, text, content.to_display):
        points = [
            apply(content.to_display, *point)
            for glyph in match
            for point in glyph.quad
        ]
        found.append(tuple(sum(axis) / len(points) for axis in zip(*points)))

    return found


def qt_centers(path, text):
    """QtPdf'in kendi sırasıyla geçişler, aynı koordinatlarda."""
    with open_document(path) as document:
        height = document.pagePointSize(0).height()
        whole = document.getAllText(0).text()
        found, at = [], whole.find(text)

        while at >= 0:
            area = document.getSelectionAtIndex(0, at, len(text)).boundingRectangle()
            found.append((area.center().x(), height - area.center().y()))
            at = whole.find(text, at + 1)

    return found


@pytest.mark.parametrize("is_upright", [True, False])
@pytest.mark.parametrize("angle", ANGLES)
def test_order_on_the_screen_selects_the_right_instruction(
    tmp_path, output, angle, is_upright
):
    source = rotated(tmp_path, angle, is_upright)
    content = content_of(source)
    seen = centers(content, WORD)
    in_stream = [glyph.show.instruction.index for glyph in content.glyphs[::3]]

    # Yukarıdan aşağıya, sonra soldan sağa.
    assert seen == sorted(seen, key=lambda place: (-round(place[1]), place[0]))
    # QtPdf aynı dört yeri bulur; kendi sırası bir kimlik değildir.
    assert sorted(qt_centers(source, WORD)) == [
        pytest.approx(place, abs=4) for place in sorted(seen)
    ]

    for occurrence, place in enumerate(seen):
        output.unlink(missing_ok=True)
        edit_text(source, output, 0, WORD, "Yok", occurrence)
        after = content_of(output)

        assert centers(after, "Yok") == [pytest.approx(place, abs=2)]
        assert qt_centers(output, "Yok") == [pytest.approx(place, abs=4)]
        assert centers(after, WORD) == [
            pytest.approx(other) for other in seen if other != place
        ]
        # Değişen işlem, ekrandaki bu yeri çizen işlemdir.
        match = find_text(content.glyphs, WORD, content.to_display)[occurrence]
        changed = in_stream.index(match[0].show.instruction.index)
        assert after.glyphs[changed * 3].text == "Y"


@pytest.mark.parametrize("angle", ANGLES)
def test_point_on_the_screen_selects_the_occurrence(tmp_path, output, angle):
    source = rotated(tmp_path, angle, True)

    for place in centers(content_of(source), WORD):
        output.unlink(missing_ok=True)
        edit_text(source, output, 0, WORD, "Yok", at=place)

        assert centers(content_of(output), "Yok") == [pytest.approx(place, abs=2)]

    with pytest.raises(EditRefused, match="empty_selection"):
        edit_text(source, tmp_path / "other.pdf", 0, WORD, "Yok", at=(5, 5))


def test_repeated_text_is_not_guessed(tmp_path, output):
    with pytest.raises(EditRefused, match="ambiguous_selection"):
        edit_text(rotated(tmp_path, 90, True), output, 0, WORD, "Yok")

    assert not output.exists()


@pytest.mark.parametrize(
    "hidden",
    [
        b"BT /F1 20 Tf 700 750 Td (Kod) Tj ET",
        b"q 0 0 1 1 re W n BT /F1 20 Tf 72 750 Td (Kod) Tj ET Q",
        b"BT /F1 20 Tf 72 750 Td (Kod) Tj ET 1 g 60 740 90 30 re f 0 g",
        b"1 g BT /F1 20 Tf 72 750 Td (Kod) Tj ET 0 g",
        b"BT /F1 20 Tf 3 Tr 72 750 Td (Kod) Tj 0 Tr ET",
    ],
    ids=["outside", "clipped", "covered", "white", "invisible"],
)
def test_unseen_copy_does_not_shift_the_selection(tmp_path, output, hidden):
    """Kullanıcı üç geçiş görür; dosyada dört tane var."""
    shown = b"".join(
        b" BT /F1 20 Tf 72 %d Td (Kod) Tj ET" % y for y in (700, 600, 500)
    )
    source = fixtures.build(
        tmp_path / "source.pdf",
        lambda pdf: fixtures.add_page(
            pdf, hidden + shown, Font=Dictionary(F1=fixtures.core_font())
        ),
    )

    for occurrence in range(4):
        with pytest.raises(EditRefused, match="ambiguous_selection"):
            edit_text(source, output, 0, WORD, "Yok", occurrence)

    assert not output.exists()
    edit_text(source, output, 0, WORD, "Yok", at=(85, 607))

    assert [round(y / 100) for _, y in centers(content_of(output), "Yok")] == [6]


@pytest.mark.parametrize("angle", ANGLES)
def test_edit_of_another_occurrence_is_never_published(tmp_path, output, angle):
    source = rotated(tmp_path, angle, True)
    current = {}

    def change(pdf):
        content = read_page(pdf, 0)
        first, second, *_ = find_text(content.glyphs, WORD, content.to_display)
        current.update(before=content, selection=first)
        replace_text(pdf, content, second, "Yok")

    with pytest.raises(OutputMismatch):
        save_edited(
            source,
            output,
            change,
            lambda candidate: check_text_edit(
                source, candidate, 0, **current, text="Yok"
            ),
        )

    assert not output.exists()


SHOWN = b"BT /F1 24 Tf 72 700 Td (Eski) Tj ET"
MARKED = b"/P <</MCID 0>> BDC " + SHOWN + b" EMC"


def tagged(tmp_path, content=MARKED, above=None, parents=0, **keys):
    """`keys` metnin yapı öğesine, `above` onun üstündeki öğeye yazılır."""

    def document(pdf):
        page = fixtures.add_page(
            pdf,
            content,
            Font=Dictionary(F1=fixtures.core_font()),
            Properties=Dictionary(Pr1=Dictionary(ActualText=String("Eski"))),
        )
        root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
        section = pdf.make_indirect(
            Dictionary(Type=Name.StructElem, S=Name.Sect, P=root, **(above or {}))
        )
        text = pdf.make_indirect(
            Dictionary(
                Type=Name.StructElem, S=Name.P, P=section, Pg=page.obj, K=0, **keys
            )
        )
        section.K, root.K = text, section
        root.ParentTree = pdf.make_indirect(
            Dictionary(Nums=Array([0, Array([text])]))
        )
        page.obj.StructParents = parents
        pdf.Root.StructTreeRoot = root
        pdf.Root.MarkInfo = Dictionary(Marked=True)

    return fixtures.build(tmp_path / "source.pdf", document)


def test_tagged_text_is_edited_and_reads_the_same_everywhere(tmp_path, output):
    source = tagged(tmp_path)
    edit_text(source, output, 0, "Eski", "Yeni")

    # Ekrandaki (kendi okuyucumuz), kopyalanan ve ayıklanan metin.
    assert "".join(glyph.text for glyph in content_of(output).glyphs) == "Yeni"
    assert qt_text(output, 0).strip() == pypdf_text(output, 0).strip() == "Yeni"

    with pikepdf.open(output) as pdf:
        assert pdf.Root.StructTreeRoot.K.K.K == 0
        assert b"/MCID 0" in pdf.pages[0].Contents.read_bytes()


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"ActualText": String("Eski")}, "actual_text"),
        ({"above": {"ActualText": String("Eski")}}, "actual_text"),
        ({"Alt": String("Eski")}, "alternate_text"),
        ({"E": String("Eski")}, "alternate_text"),
        # Yapı ağacındaki yeri bulunamayan metnin ne dediği bilinemez.
        ({"parents": 7}, "unreadable_structure"),
        ({"content": MARKED.replace(b"0>>", b"4>>")}, "unreadable_structure"),
        (
            {"content": b"/Span <</ActualText (Eski)>> BDC " + SHOWN + b" EMC"},
            "actual_text",
        ),
        ({"content": b"/Span /Pr1 BDC " + SHOWN + b" EMC"}, "actual_text"),
    ],
    ids=[
        "element", "parent", "alt", "expansion", "no_parents", "no_element",
        "inline", "named",
    ],
)
def test_text_with_another_meaning_in_the_document_is_refused(
    tmp_path, output, options, reason
):
    with pytest.raises(EditRefused, match=reason):
        edit_text(tagged(tmp_path, **options), output, 0, "Eski", "Yeni")

    assert not output.exists()


def test_why_actual_text_is_refused(tmp_path):
    """Yalnızca sayfadaki metin değişseydi kopyalanan metin eski kalırdı."""
    source = tagged(
        tmp_path,
        b"/Span <</MCID 0 /ActualText (Eski)>> BDC "
        + SHOWN.replace(b"Eski", b"Yeni")
        + b" EMC",
    )

    assert qt_text(source, 0).strip() == "Eski"
    assert pypdf_text(source, 0).strip() == "Yeni"


def test_form_that_is_an_element_of_its_own(tmp_path, output):
    def document(pdf):
        form = pdf.make_stream(
            SHOWN,
            Type=Name.XObject,
            Subtype=Name.Form,
            BBox=Array([0, 0, 595, 842]),
            StructParent=0,
            Resources=Dictionary(Font=Dictionary(F1=fixtures.core_font())),
        )
        fixtures.add_page(pdf, b"/Fm1 Do", XObject=Dictionary(Fm1=form))
        root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
        figure = pdf.make_indirect(
            Dictionary(S=Name.Figure, P=root, Alt=String("Eski yazan logo"))
        )
        root.K = figure
        root.ParentTree = Dictionary(Nums=Array([0, figure]))
        pdf.Root.StructTreeRoot = root

    source = fixtures.build(tmp_path / "source.pdf", document)

    with pytest.raises(EditRefused, match="alternate_text"):
        edit_text(source, output, 0, "Eski", "Yeni")
