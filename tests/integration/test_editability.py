"""Gerçek PDF yapılarında hangi metnin düzenlenebildiği ve nedeni."""

import pytest
from pikepdf import Array, Dictionary, Name, OutlineItem, String

from pdf_reme.application.editing.editability import (
    EditAction,
    glyph_decision,
    page_decision,
    selection_decision,
)
from pdf_reme.domain.document.editability import EditabilityReason as Reason
from pdf_reme.infrastructure.pdf.content.budget import ContentLimits
from pdf_reme.infrastructure.pdf.content.page_content_reader import (
    read_page_content,
)
from pdf_reme.infrastructure.pdf.opened_document import OpenedDocument
from tests.integration.editing_samples import (
    add_page,
    core_font,
    make_form,
    write_document,
)

LIMITS = ContentLimits()
PLAIN = b"BT /F1 12 Tf 1 0 0 1 60 700 Tm (Free) Tj ET\n"
WORD = b"BT /F1 12 Tf 1 0 0 1 60 600 Tm (Word) Tj ET\n"


def read(path, build, limits=LIMITS):
    write_document(path, build)

    with OpenedDocument.open(
        path, allow_encrypted=False, allow_signed=False
    ) as document:
        return read_page_content(
            document, document.page_reference(0), limits=limits
        )


def text(content, wanted):
    """İlk harfinden bulunan, ardışık çizilmiş metin."""
    joined = "".join(
        glyph.text if isinstance(glyph.text, str) else "?"
        for glyph in content.glyphs
    )
    start = joined.index(wanted)

    return content.glyphs[start : start + len(wanted)]


def reasons(content, wanted, action=EditAction.REPLACE_TEXT):
    return selection_decision(content, text(content, wanted), action).reasons


def page_with(content, change=lambda pdf, page: None):
    def build(pdf):
        change(pdf, add_page(pdf, content, F1=core_font()))

    return build


def test_ordinary_text_allows_every_action(tmp_path):
    content = read(tmp_path / "a.pdf", page_with(PLAIN))

    for action in EditAction:
        assert not reasons(content, "Free", action)


@pytest.mark.parametrize(
    ("before", "after", "reason", "blocks_selecting"),
    [
        (b"/Span <</ActualText (Other)>> BDC\n", b"EMC\n", Reason.ALTERNATE_TEXT, False),
        (b"/Figure <</Alt (Other)>> BDC\n", b"EMC\n", Reason.ALTERNATE_TEXT, False),
        (b"/Span <</E (Other)>> BDC\n", b"EMC\n", Reason.ALTERNATE_TEXT, False),
        (b"/Span <</ActualText (A)>> BDC /P BMC\n", b"EMC EMC\n", Reason.ALTERNATE_TEXT, False),
        (b"/OC /Missing BDC\n", b"EMC\n", Reason.HIDDEN_LAYER, True),
        (b"3 Tr\n", b"0 Tr\n", Reason.UNSUPPORTED_TEXT_MODE, True),
        (b"1 Tr\n", b"0 Tr\n", Reason.UNSUPPORTED_TEXT_MODE, False),
    ],
)
def test_one_blocked_text_does_not_block_the_others(
    tmp_path, before, after, reason, blocks_selecting
):
    content = read(tmp_path / "a.pdf", page_with(before + WORD + after + PLAIN))

    assert reasons(content, "Word") == {reason}
    assert reasons(content, "Word", EditAction.DELETE_TEXT) == {reason}
    assert bool(reasons(content, "Word", EditAction.SELECT)) == blocks_selecting
    assert not reasons(content, "Word", EditAction.READ)
    assert not reasons(content, "Free")


def test_mark_of_a_form_does_not_end_the_mark_around_it(tmp_path):
    def build(pdf):
        form = make_form(pdf, b"EMC EMC " + WORD)
        form.Resources = Dictionary(Font=Dictionary(F1=core_font()))
        add_page(
            pdf,
            b"/Span <</ActualText (Other)>> BDC /X1 Do EMC\n" + PLAIN,
            xobjects={"X1": form},
            F1=core_font(),
        )

    content = read(tmp_path / "a.pdf", build)

    assert reasons(content, "Word") == {Reason.ALTERNATE_TEXT}
    assert not reasons(content, "Free")


def layered(describe, *, entry=lambda first, second: first):
    """`Word` bir katmandadır; `describe` belge ayarını verir."""

    def change(pdf, page):
        first, second = (
            pdf.make_indirect(Dictionary(Type=Name.OCG, Name=String(name)))
            for name in ("first", "second")
        )
        configuration = describe(first, second)
        page.Resources.Properties = Dictionary(L1=entry(first, second))
        pdf.Root.OCProperties = Dictionary(
            OCGs=Array([first, second]), D=configuration
        )

    return page_with(b"/OC /L1 BDC\n" + WORD + b"EMC\n" + PLAIN, change)


def off(*names):
    def describe(first, second):
        groups = {"first": first, "second": second}

        return Dictionary(OFF=Array([groups[name] for name in names]))

    return describe


def member(policy=None, expression=None):
    def entry(first, second):
        membership = Dictionary(Type=Name.OCMD, OCGs=Array([first, second]))

        if policy:
            membership.P = Name(policy)

        if expression:
            membership.VE = expression(first, second)

        return membership

    return entry


@pytest.mark.parametrize(
    ("build", "is_visible"),
    [
        (layered(off()), True),
        (layered(off("first")), False),
        (layered(off("second")), True),
        (layered(lambda first, _: Dictionary(BaseState=Name.OFF)), False),
        (
            layered(
                lambda first, _: Dictionary(
                    BaseState=Name.OFF, ON=Array([first])
                )
            ),
            True,
        ),
        # Aynı katman hem açık hem kapalı yazılmış.
        (
            layered(
                lambda first, _: Dictionary(
                    ON=Array([first]), OFF=Array([first])
                )
            ),
            False,
        ),
        # Görünürlüğü yakınlaştırmaya bağlı.
        (
            layered(
                lambda first, _: Dictionary(
                    AS=Array(
                        [
                            Dictionary(
                                Event=Name.View,
                                Category=Array([Name.Zoom]),
                                OCGs=Array([first]),
                            )
                        ]
                    )
                )
            ),
            False,
        ),
        (layered(off("first"), entry=member()), True),
        (layered(off("first", "second"), entry=member()), False),
        (layered(off("first"), entry=member("/AllOn")), False),
        (layered(off("first"), entry=member("/AnyOff")), True),
        (layered(off("first"), entry=member("/AllOff")), False),
        (layered(off(), entry=member("/Nonsense")), False),
        (
            layered(
                off("first"),
                entry=member(
                    expression=lambda first, second: Array(
                        [Name.And, second, Array([Name.Not, first])]
                    )
                ),
            ),
            True,
        ),
        (
            layered(
                off("first"),
                entry=member(
                    expression=lambda first, second: Array(
                        [Name.And, first, second]
                    )
                ),
            ),
            False,
        ),
        (
            layered(
                off(), entry=member(expression=lambda *_: Array([Name.Xor]))
            ),
            False,
        ),
    ],
)
def test_only_a_surely_visible_layer_is_editable(tmp_path, build, is_visible):
    content = read(tmp_path / "a.pdf", build)
    expected = set() if is_visible else {Reason.HIDDEN_LAYER}

    assert reasons(content, "Word") == expected
    assert reasons(content, "Word", EditAction.SELECT) == expected
    assert not reasons(content, "Free")


def tagged(make_elements):
    """`Word` etiketlidir (MCID 0); `make_elements` kökün altındaki yapıyı
    kurup işaretin elemanını verir."""

    def change(pdf, page):
        root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
        element = make_elements(pdf, root)
        root.ParentTree = Dictionary(Nums=Array([0, Array([element])]))
        page.StructParents = 0
        pdf.Root.StructTreeRoot = root

    return page_with(b"/P <</MCID 0>> BDC\n" + WORD + b"EMC\n" + PLAIN, change)


def element(pdf, parent, **entries):
    return pdf.make_indirect(
        Dictionary(Type=Name.StructElem, S=Name.P, P=parent, **entries)
    )


def cyclic(pdf, root):
    first = element(pdf, root)
    first.P = element(pdf, first)

    return first


@pytest.mark.parametrize(
    ("make_elements", "expected"),
    [
        (element, set()),
        (
            lambda pdf, root: element(pdf, root, ActualText=String("Other")),
            {Reason.ALTERNATE_TEXT},
        ),
        (
            lambda pdf, root: element(
                pdf, element(pdf, root, Alt=String("Other"))
            ),
            {Reason.ALTERNATE_TEXT},
        ),
        (cyclic, {Reason.UNSUPPORTED_STRUCTURE}),
        (lambda pdf, root: 5, {Reason.UNSUPPORTED_STRUCTURE}),
    ],
)
def test_alternate_text_is_found_in_the_structure_tree(
    tmp_path, make_elements, expected
):
    content = read(tmp_path / "a.pdf", tagged(make_elements))

    assert reasons(content, "Word") == expected
    assert not reasons(content, "Free")


def test_text_drawn_twice_is_refused_for_changes_only(tmp_path):
    shadow = WORD.replace(b"60 600", b"60.7 599.5")
    content = read(tmp_path / "a.pdf", page_with(shadow + WORD + PLAIN))

    assert reasons(content, "Word") == {Reason.DUPLICATED_TEXT}
    assert not reasons(content, "Word", EditAction.SELECT)
    # İki kopya birlikte seçilirse geriye iz kalmaz.
    both = content.glyphs[:8]
    assert (
        Reason.DUPLICATED_TEXT
        not in selection_decision(content, both, EditAction.DELETE_TEXT).reasons
    )


def test_unknown_letter_can_be_selected_but_not_read_or_changed(tmp_path):
    def build(pdf):
        font = core_font()
        font.Encoding = Dictionary(
            BaseEncoding=Name.WinAnsiEncoding,
            Differences=Array([ord("W"), Name("/unknown_name")]),
        )
        font.FirstChar, font.LastChar = 0, 255
        font.Widths = Array([500] * 256)
        add_page(pdf, WORD + PLAIN, F1=font)

    content = read(tmp_path / "a.pdf", build)

    assert reasons(content, "?ord") == {Reason.UNKNOWN_CHARACTER}
    assert reasons(content, "?ord", EditAction.READ) == {
        Reason.UNKNOWN_CHARACTER
    }
    assert not reasons(content, "?ord", EditAction.SELECT)
    # Aynı kelimenin bilinen harfleri kullanılabilir.
    assert not reasons(content, "ord")


def test_gap_inside_a_command_is_a_scattered_selection(tmp_path):
    content = read(tmp_path / "a.pdf", page_with(WORD))
    word = text(content, "Word")

    assert selection_decision(
        content, (word[0], word[2]), EditAction.REPLACE_TEXT
    ).reasons == {Reason.SCATTERED_SELECTION}
    assert selection_decision(content, (), EditAction.SELECT).reasons == {
        Reason.EMPTY_SELECTION
    }


@pytest.mark.parametrize("broken", [b"(unfinished", b"<4", b"q 1 0 0 1 0 0 cm ]"])
def test_damaged_content_can_be_read_but_not_changed(tmp_path, broken):
    content = read(tmp_path / "a.pdf", page_with(WORD + broken))

    assert reasons(content, "Word") >= {Reason.DAMAGED_CONTENT}
    assert not reasons(content, "Word", EditAction.READ)


def test_page_over_the_limits_allows_nothing(tmp_path):
    content = read(
        tmp_path / "a.pdf",
        page_with(WORD * 50),
        limits=ContentLimits(objects=100),
    )

    for action in EditAction:
        assert page_decision(content, action).reasons == {
            Reason.CONTENT_LIMIT_EXCEEDED
        }


def test_document_features_outside_the_text_do_not_block_it(tmp_path):
    """Saydamlık, kırpma ve yer imi tek başına engel değildir."""

    def change(pdf, page):
        page.Resources.ExtGState = Dictionary(
            G1=Dictionary(ca=0.5, BM=Name.Multiply)
        )

        with pdf.open_outline() as outline:
            outline.root.append(OutlineItem("Start", 0))

    content = read(
        tmp_path / "a.pdf",
        page_with(b"q 0 0 500 800 re W n /G1 gs\n" + WORD + b"Q\n", change),
    )

    assert all(
        glyph_decision(glyph, EditAction.REPLACE_TEXT).is_allowed
        for glyph in content.glyphs
    )
