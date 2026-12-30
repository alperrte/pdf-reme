"""Harf, görsel ve formdan belgedeki özgün komuta dönüş; kaynak ve kullanım
kimliği."""

import pikepdf
import pytest
from page_content_samples import (
    add_form,
    add_image,
    issue_counts,
    open_document,
    origins,
    read_page,
    simple_font,
    texts,
    write_page,
)
from pikepdf import Array, Dictionary, Name

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Box, Matrix
from pdf_reme.domain.document.page_content import ContentIssueKind
from pdf_reme.domain.document.source import ContentSpan, StreamPosition
from pdf_reme.infrastructure.pdf.content.page_content_reader import (
    read_page_content,
    read_source_bytes,
)

TEXT_BEFORE_IMAGE = b"BT /F1 10 Tf (A) Tj ET "


@pytest.fixture
def path(tmp_path):
    return tmp_path / "belge.pdf"


def _commands(path, items="glyphs"):
    """Nesneleri çizen komutların, belgeden yeniden okunan baytları."""
    with open_document(path) as document:
        content = read_page_content(document, document.page_reference(0))

        return [
            read_source_bytes(document, content, item.source)
            for item in getattr(content, items)
        ]


def _span(first, start, last, end):
    return ContentSpan(StreamPosition(first, start), StreamPosition(last, end))


def test_every_letter_leads_back_to_its_own_command(path):
    commands = [
        b"(tekrar) Tj",
        b"[(tek) -20 (rar)] TJ",
        b"( tekr\\141r)Tj",
        b"<74656b726172>  Tj",
        b"(tekrar)\n'",
        b"0 0 (te\\\nkrar) \"",
    ]
    write_page(path, b"BT /F1 10 Tf " + b" ".join(commands) + b" ET")
    found = [b"".join(pieces) for pieces in _commands(path)]
    content = read_page(path)

    assert len(found) == 6 * len("tekrar") + 1
    assert list(dict.fromkeys(found)) == commands
    assert texts(content).replace(" ", "") == "tekrar" * 6


def test_equal_words_have_separate_identities(path):
    write_page(path, b"BT /F1 10 Tf (ada) Tj (ada) Tj (ada) Tj ET")
    glyphs = read_page(path).glyphs
    sources = list(dict.fromkeys(glyph.source for glyph in glyphs))

    assert [source.instruction for source in sources] == [2, 3, 4]
    assert [source.span for source in sources] == [
        _span(0, 13, 0, 21),
        _span(0, 22, 0, 30),
        _span(0, 31, 0, 39),
    ]
    assert len({(g.source, g.element, g.offset) for g in glyphs}) == 9


def test_command_boundaries_belong_to_the_right_stream(path):
    write_page(
        path, b"BT /F1 10 Tf (A) Tj", b"(B) Tj", b"", b"(C)", b"Tj ET"
    )

    assert [glyph.source.span for glyph in read_page(path).glyphs] == [
        _span(0, 13, 0, 19),
        _span(1, 0, 1, 6),
        _span(3, 0, 4, 2),
    ]
    assert _commands(path) == [(b"(A) Tj",), (b"(B) Tj",), (b"(C)", b"Tj")]


def test_reused_stream_is_two_places(path):
    """Aynı akış nesnesi `/Contents` içinde iki kez yer alabilir."""

    def change(pdf):
        page = pdf.pages[0].obj
        first, text = page.Contents
        page.Contents = Array([first, text, text])

    write_page(path, b"BT /F1 10 Tf", b"(A) Tj", change=change)
    first, second = read_page(path).glyphs

    assert first.source.span == _span(1, 0, 1, 6)
    assert second.source.span == _span(2, 0, 2, 6)
    assert first.source.instruction != second.source.instruction
    assert (first.origin.x, second.origin.x) == (0, 5)


def test_offsets_are_those_of_the_decoded_stream(path):
    def compress(pdf):
        page = pdf.pages[0].obj
        page.Contents = pdf.make_stream(page.Contents.read_bytes())

    content = b"% aciklama\nBT  /F1\t10 Tf\r\n(A)   Tj ET"
    write_page(path, content, change=compress)

    with pikepdf.open(path) as pdf:
        assert pdf.pages[0].obj.Contents.get("/Filter") == Name.FlateDecode

    [glyph] = read_page(path).glyphs
    start = content.index(b"(A)")

    assert glyph.source.span == _span(0, start, 0, start + 8)
    assert _commands(path) == [(b"(A)   Tj",)]


def _add_label_form(pdf, **entries):
    return add_form(
        pdf,
        "/Fm1",
        b"BT /F1 10 Tf 1 2 Td (AB) Tj ET",
        **{
            "/Resources": Dictionary(Font=Dictionary(F1=simple_font())),
            **entries,
        },
    )


def test_two_uses_of_a_form_are_separate_occurrences(path):
    write_page(
        path,
        b"q 1 0 0 1 100 0 cm /Fm1 Do Q q 2 0 0 2 0 50 cm /Fm1 Do Q",
        change=_add_label_form,
    )
    content = read_page(path)
    first, second = content.forms

    assert first.resource == second.resource
    assert first.source != second.source
    assert (first.content_path, second.content_path) == ((2,), (6,))
    assert [glyph.source.form_path for glyph in content.glyphs] == [
        (2,),
        (2,),
        (6,),
        (6,),
    ]
    assert origins(content) == [(101, 2), (106, 2), (2, 54), (12, 54)]
    assert _commands(path) == [(b"(AB) Tj",)] * 4
    assert _commands(path, "forms") == [(b"/Fm1 Do",)] * 2


def test_form_matrix_applies_before_the_page_matrix(path):
    write_page(
        path,
        b"2 0 0 2 0 0 cm /Fm1 Do",
        change=lambda pdf: _add_label_form(
            pdf, **{"/Matrix": Array([1, 0, 0, 1, 10, 0])}
        ),
    )
    content = read_page(path)

    assert content.forms[0].matrix == Matrix(2, 0, 0, 2, 20, 0)
    assert origins(content) == [(22, 4), (32, 4)]


def test_nested_forms_keep_their_own_names(path):
    """`/F1` üç sözlükte üç ayrı fonttur, `/Fm1` iki sözlükte iki ayrı
    formdur."""

    def change(pdf):
        outer = add_form(
            pdf,
            "/Fm1",
            b"BT /F1 10 Tf (BB) Tj ET 1 0 0 1 0 100 cm /Fm1 Do",
            **{
                "/Resources": Dictionary(
                    Font=Dictionary(F1=simple_font(width=1000))
                )
            },
        )
        add_form(
            pdf,
            "/Fm1",
            b"BT /F1 10 Tf (CC) Tj ET",
            owner=outer,
            **{
                "/Resources": Dictionary(
                    Font=Dictionary(F1=simple_font(width=2000))
                )
            },
        )

    write_page(
        path,
        b"/Fm1 Do BT /F1 10 Tf 0 200 Td (AA) Tj ET",
        change=change,
    )
    content = read_page(path)

    assert texts(content) == "BBCCAA"
    assert origins(content) == [
        *((0, 0), (10, 0)),
        *((0, 100), (20, 100)),
        *((0, 200), (5, 200)),
    ]
    assert [form.source.form_path for form in content.forms] == [(), (0,)]
    assert [form.resource.form_path for form in content.forms] == [(), (0,)]
    assert content.forms[1].content_path == (0, 5)
    assert len({form.resource.object_id for form in content.forms}) == 2
    assert [glyph.style.font.form_path for glyph in content.glyphs[::2]] == [
        (0,),
        (0, 5),
        (),
    ]


def test_missing_name_is_not_taken_from_the_page(path):
    write_page(
        path,
        b"/Fm1 Do",
        change=lambda pdf: _add_label_form(pdf, **{"/Resources": Dictionary()}),
    )
    content = read_page(path)

    assert not content.glyphs
    assert len(content.unresolved_text) == 1
    assert issue_counts(content) == {ContentIssueKind.MISSING_RESOURCE: 1}


def test_form_without_a_dictionary_uses_that_of_its_place(path):
    def change(pdf):
        form = _add_label_form(pdf)
        del form.Resources

    write_page(path, b"/Fm1 Do", change=change)
    content = read_page(path)

    assert texts(content) == "AB"
    assert content.glyphs[0].style.font.form_path == ()


def test_inner_form_without_a_dictionary_is_not_certain(path):
    """Standart sayfanın, görüntüleyiciler dıştaki formun fontunu seçer."""

    def change(pdf):
        outer = add_form(
            pdf,
            "/Fm1",
            b"BT /F1 10 Tf (A) Tj ET /Fm2 Do BT /F1 10 Tf (C) Tj ET",
            **{"/Resources": Dictionary(Font=Dictionary(F1=simple_font()))},
        )
        add_form(pdf, "/Fm2", b"BT /F1 10 Tf (B) Tj ET", owner=outer)

    write_page(path, b"/Fm1 Do", change=change)
    content = read_page(path)

    assert [(glyph.text, glyph.reasons) for glyph in content.glyphs] == [
        ("A", frozenset()),
        ("B", {EditabilityReason.DAMAGED_CONTENT}),
        ("C", frozenset()),
    ]


def test_commands_read_from_image_data_are_never_certain(path):
    """Verinin içindeki `EI`, qpdf için görselin sonudur."""
    data = b"ab EI BT /F1 12 Tf 10 300 Td (YOK) Tj ET %"
    image = b"BI /W %d /H 1 /BPC 8 /CS /G ID " % len(data)
    write_page(path, TEXT_BEFORE_IMAGE + image + data + b" EI")
    content = read_page(path)
    before, *ghosts = content.glyphs

    assert before.reasons == frozenset()
    assert texts(content) == "AYOK"
    assert all(
        EditabilityReason.DAMAGED_CONTENT in glyph.reasons for glyph in ghosts
    )
    assert not content.is_complete
    assert content.issues[0].kind is ContentIssueKind.DAMAGED_CONTENT


def test_doubt_reaches_every_image_form_and_letter_that_follows(path):
    """Görselin verisindeki `cm` ve `Do`, sonraki nesnelerin yerini de
    değiştirir; `Q` ve form sınırı bunu düzeltmez."""

    def change(pdf):
        image = add_image(pdf, "/Im1")
        inner = Dictionary(XObject=Dictionary(Im9=image))
        content = b"BT /F1 10 Tf (F) Tj ET /Im9 Do"
        add_form(pdf, "/Fm1", content, **{"/Resources": inner})

    data = b"ab EI 50 0 0 50 300 300 cm /Im1 Do %"
    image = b"BI /W %d /H 1 /BPC 8 /CS /G ID " % len(data)
    write_page(
        path,
        b"/Im1 Do /Fm1 Do q " + image + data + b"\nEI Q /Im1 Do /Fm1 Do",
        change=change,
    )
    content = read_page(path)

    assert not content.is_complete
    # Önce: görsel, form içindeki. Sonra: satır içi, verideki, asıl, formdaki.
    assert [item.is_doubtful for item in content.images] == [
        *(False, False),
        *(True, True, True, True),
    ]
    assert [form.is_doubtful for form in content.forms] == [False, True]
    assert [
        EditabilityReason.DAMAGED_CONTENT in item.reasons
        for item in (*content.glyphs, *content.unresolved_text)
    ] == [False, True]


def test_form_changes_nothing_in_its_surroundings(path):
    def change(pdf):
        add_form(
            pdf,
            "/Fm1",
            b"9 0 0 9 9 9 cm 1 0 0 rg 9 Tc 0 0 1 1 re W n q q "
            b"/Yok 1 Tf BT 5 5 Td",
            **{"/Resources": Dictionary()},
        )

    write_page(
        path, b"/F1 10 Tf BT (A) Tj ET /Fm1 Do BT (AB) Tj ET", change=change
    )
    before, *after = read_page(path).glyphs

    assert [glyph.origin.x for glyph in after] == [0, 5]
    assert after[0].style is before.style


def test_form_starts_with_the_state_of_its_place(path):
    def change(pdf):
        add_form(pdf, "/Fm1", b"BT (AB) Tj ET Q")

    write_page(
        path, b"q 1 0 0 rg /F1 10 Tf 2 Tc /Fm1 Do Q", change=change
    )
    content = read_page(path)

    assert origins(content) == [(0, 0), (7, 0)]
    assert content.glyphs[0].style.fill_color.components == (1, 0, 0)
    # Formdaki fazla `Q`, sayfanın sakladığı durumu geri getiremez.
    assert issue_counts(content) == {ContentIssueKind.UNBALANCED_STATE: 1}


def test_content_of_a_form_is_clipped(path):
    write_page(
        path,
        b"/Fm1 Do BT /F1 10 Tf (A) Tj ET",
        change=_add_label_form,
    )

    assert [
        glyph.style.is_clipped for glyph in read_page(path).glyphs
    ] == [True, True, False]


@pytest.mark.parametrize("length", [1, 2, 3])
def test_form_that_draws_itself_is_entered_once(path, length):
    def change(pdf):
        names = [f"/Fm{number + 1}" for number in range(length)]

        for number, name in enumerate(names):
            follower = names[(number + 1) % length]
            add_form(
                pdf,
                name,
                b"BT /F1 10 Tf (A) Tj ET " + follower.encode() + b" Do",
            )

    write_page(path, b"/Fm1 Do BT /F1 10 Tf (Z) Tj ET", change=change)
    content = read_page(path)

    assert texts(content) == "A" * length + "Z"
    assert len(content.forms) == length
    assert issue_counts(content) == {ContentIssueKind.CYCLIC_FORM: 1}


def test_repeated_use_is_not_a_cycle(path):
    write_page(path, b"/Fm1 Do " * 50, change=_add_label_form)
    content = read_page(path)

    assert content.is_complete
    assert len(content.forms) == 50
    assert len({glyph.source for glyph in content.glyphs}) == 50


def test_transparent_group_hides_the_exact_color(path):
    def change(pdf):
        pdf.pages[0].obj.Resources.ExtGState = Dictionary(
            G1=Dictionary(ca=0.5)
        )
        group = Dictionary(S=Name.Transparency)
        _add_label_form(pdf, **{"/Group": group})

    write_page(path, b"/Fm1 Do /G1 gs /Fm1 Do", change=change)
    opaque, _, transparent, _ = read_page(path).glyphs

    assert opaque.style.fill_color.components == (0,)
    assert not hasattr(transparent.style.fill_color, "components")


def test_images_are_found_with_their_place_and_use(path):
    def change(pdf):
        image = add_image(pdf, "/Im1")
        inner = Dictionary(XObject=Dictionary(Im9=image))
        add_form(
            pdf, "/Fm1", b"3 0 0 4 0 0 cm /Im9 Do", **{"/Resources": inner}
        )

    inline = b"BI /W 9 /H 1 /BPC 8 /CS /G ID (x) Tj Q\n EI"
    write_page(
        path,
        b"q 50 0 0 40 10 20 cm /Im1 Do Q q 0 30 -30 0 90 0 cm /Im1 Do Q "
        b"0 0 9 9 re W n q 7 0 0 8 1 1 cm " + inline + b" Q /Fm1 Do",
        change=change,
    )
    content = read_page(path)
    first, second, third, fourth = content.images

    assert content.is_complete
    assert not content.glyphs
    assert first.quad.bounds == Box(10, 20, 60, 60)
    assert second.quad.bounds == Box(60, 0, 90, 30)
    assert third.quad.bounds == Box(1, 1, 8, 9)
    assert fourth.matrix == Matrix(3, 0, 0, 4, 0, 0)
    assert [image.is_clipped for image in content.images] == [
        *(False, False),
        *(True, True),
    ]
    # Tek kaynak, üç kullanım; satır içi görselin kaynağı yoktur.
    assert third.resource is None
    assert first.resource is second.resource
    assert first.resource.object_id == fourth.resource.object_id
    assert (fourth.resource.name, fourth.resource.form_path) == ("/Im9", (15,))
    assert len({image.source for image in content.images}) == 4
    assert _commands(path, "images") == [
        (b"/Im1 Do",),
        (b"/Im1 Do",),
        (inline,),
        (b"/Im9 Do",),
    ]


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        (b"/Yok Do", ContentIssueKind.MISSING_RESOURCE),
        (b"/Ps Do", ContentIssueKind.UNSUPPORTED_XOBJECT),
        (b"5 Do", ContentIssueKind.INVALID_OPERANDS),
        (b"1 0 0 cm /Im1 Do", ContentIssueKind.INVALID_GEOMETRY),
        (b"/BadMatrix Do", ContentIssueKind.INVALID_GEOMETRY),
    ],
)
def test_object_that_cannot_be_read_is_reported(path, command, kind):
    def change(pdf):
        add_image(pdf, "/Im1")
        add_image(pdf, "/Ps").Subtype = Name.PS
        add_form(pdf, "/BadMatrix", b"", **{"/Matrix": Array([1, 0])})

    write_page(path, command, change=change)
    content = read_page(path)

    assert kind in issue_counts(content)
    assert not content.images
    assert not content.forms


def _write_inherited(path):
    """qpdf kaydederken mirası sayfaya kopyalar; bu yüzden dosya elle
    yazılır."""
    content = b"BT /F1 10 Tf (AB) Tj ET"
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        (
            b"<</Type/Pages/Kids[3 0 R]/Count 1/MediaBox[0 0 90 90]"
            b"/Resources<</Font<</F1 5 0 R>>>>>>"
        ),
        b"<</Type/Page/Parent 2 0 R/Contents 4 0 R>>",
        b"<</Length %d>>stream\n%s\nendstream" % (len(content), content),
        (
            b"<</Type/Font/Subtype/Type1/BaseFont/Courier"
            b"/Encoding/WinAnsiEncoding>>"
        ),
    ]
    data = b"%PDF-1.4\n"
    offsets = []

    for number, value in enumerate(objects, 1):
        offsets.append(len(data))
        data += b"%d 0 obj%s\nendobj\n" % (number, value)

    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    path.write_bytes(
        data
        + b"xref\n0 6\n0000000000 65535 f \n"
        + table
        + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % len(data)
    )


def test_page_uses_inherited_resources(path):
    _write_inherited(path)
    content = read_page(path)

    assert content.is_complete
    assert texts(content) == "AB"
    assert origins(content) == [(0, 0), (6, 0)]


def test_page_without_resources_reports_its_text(path):
    def change(pdf):
        del pdf.pages[0].obj.Resources

    write_page(path, b"BT /F1 10 Tf (AB) Tj ET", change=change)
    content = read_page(path)

    assert not content.glyphs
    assert len(content.unresolved_text) == 1
    assert issue_counts(content) == {ContentIssueKind.MISSING_RESOURCE: 1}


def test_equal_names_of_direct_fonts_do_not_share_widths(path):
    """Numarası olmayan font adıyla önbelleklenir; ad her formda başka
    fonttur."""

    def change(pdf):
        for name, width in (("/Fm1", 100), ("/Fm2", 200)):
            fonts = Dictionary(F1=simple_font(width=width))
            add_form(
                pdf,
                name,
                b"BT /F1 10 Tf (AB) Tj ET",
                **{"/Resources": Dictionary(Font=fonts)},
            )

    write_page(path, b"/Fm1 Do /Fm2 Do", change=change)

    assert origins(read_page(path)) == [(0, 0), (1, 0), (0, 0), (2, 0)]
