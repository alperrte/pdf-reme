"""Denetim, yazan koddan bağımsızdır: elle bozulmuş çıktı kabul edilmemeli."""

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name

from pdf_reme.application.editing.new_text import TextFormat
from pdf_reme.application.editing.refusal import (
    EditRefusalReason as Reason,
)
from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.infrastructure.pdf.content.page_content_reader import (
    read_page_content,
)
from pdf_reme.infrastructure.pdf.editing.edit_check import check_text_edit
from pdf_reme.infrastructure.pdf.opened_document import OpenedDocument
from tests.integration.editing_samples import (
    EmbeddedFont,
    add_page,
    core_font,
    make_form,
    write_document,
)

FIRST = b"BT /F1 14 Tf 1 0 0 1 60 700 Tm (Before) Tj ET\n"
CHOSEN = b"BT /F1 14 Tf 1 0 0 1 60 650 Tm (Target) Tj ET\n"
LAST = b"BT /F1 14 Tf 1 0 0 1 60 600 Tm (Behind) Tj ET\n"
FORM = b"0.5 g 300 300 100 100 re f"
ORIGINAL = FIRST + CHOSEN + LAST + b"/X1 Do\n"
LETTER_COUNT = 0x600


def write(path, content, *, form=FORM, font="Helvetica", change=None):
    def build(pdf):
        page = add_page(
            pdf,
            content,
            xobjects={"X1": make_form(pdf, form)},
            F1=core_font(font),
        )

        if change:
            change(pdf, page)

    return write_document(path, build)


def refusal(
    tmp_path,
    content,
    text="Result",
    policy=FontPolicy.KEEP_ORIGINAL,
    *,
    original=ORIGINAL,
    chosen="Target",
    source_change=None,
    **options,
):
    """`chosen` yerine `text` yazıldığı söylenen çıktının ret nedeni."""
    before, after = tmp_path / "before.pdf", tmp_path / "after.pdf"
    write(before, original, change=source_change)
    write(after, content, **options)

    with OpenedDocument.open(
        before, allow_encrypted=False, allow_signed=False
    ) as document:
        glyphs = read_page_content(document, document.page_reference(0)).glyphs

    start = "".join(glyph.text for glyph in glyphs).index(chosen)
    selected = glyphs[start : start + len(chosen)]

    try:
        check_text_edit(
            before,
            after,
            selected,
            text,
            policy,
            TextFormat(),
            check_cancelled=lambda: None,
        )
    except EditRefusedError as error:
        (reason,) = error.reasons
        return reason

    return None


def replaced(new, content=ORIGINAL):
    return content.replace(b"(Target) Tj", new)


def test_correct_replacement_and_deletion_are_accepted(tmp_path):
    assert refusal(tmp_path, replaced(b" [(Result)] TJ ")) is None
    assert refusal(tmp_path, replaced(b" [] TJ "), "") is None


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        # Başka bir metin yazılmış veya hiç yazılmamış.
        (replaced(b" [(Resalt)] TJ "), Reason.TEXT_MISMATCH),
        (ORIGINAL, Reason.UNSELECTED_CONTENT_CHANGED),
        (replaced(b" [(Result) 9000 (Target)] TJ "), Reason.TEXT_MISMATCH),
        (replaced(b" [-400 (Result)] TJ "), Reason.TEXT_MISMATCH),
        (replaced(b" [(Res) -200 (ult)] TJ "), Reason.TEXT_MISMATCH),
        # Yanlış kelime değişmiş.
        (
            ORIGINAL.replace(b"Before", b"Result"),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        (
            replaced(b" [(Result)] TJ ").replace(b"Behind", b"Beside"),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        # Seçilmeyen metin kaymış veya silinmiş.
        (
            replaced(b" [(Result)] TJ ").replace(b"60 600", b"61 600"),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        (
            replaced(b" [(Result)] TJ ").replace(LAST, b""),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        # Eski metin de duruyor.
        (
            replaced(b" [(Result)] TJ 1 0 0 1 60 650 Tm (Target) Tj "),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        # Beyaz kutuyla örtme.
        (
            replaced(b" [(Result)] TJ ") + b"1 g 60 645 60 20 re f",
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        # Yeni metin görünmez, kaymış veya başka boyda.
        (
            replaced(b" 3 Tr [(Result)] TJ 0 Tr "),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        (
            replaced(b" 5 0 Td [(Result)] TJ "),
            Reason.UNSELECTED_CONTENT_CHANGED,
        ),
        (
            replaced(b" /F1 9 Tf [(Result)] TJ "),
            Reason.TEXT_MISMATCH,
        ),
        (replaced(b" (Result"), Reason.UNSELECTED_CONTENT_CHANGED),
    ],
)
def test_tampered_content_is_refused(tmp_path, content, expected):
    assert refusal(tmp_path, content) is expected


SENTENCE = b"(One target then more) Tj"
COLUMNS = b"[(One target) -4000 (then more)] TJ"
LABEL = b"(One target: then more) Tj"
AMOUNT = b"(One target 12,50) Tj"
SUFFIX = b"(One targets) Tj"
WIDE_SPACE = b"[(One target then) -200 ( more)] TJ"
ELLIPSIS = b"(One target... then more) Tj"
WEIGHT = b"(One target then 12 kg) Tj"


@pytest.mark.parametrize(
    ("command", "written", "accepted"),
    [
        # Doğal devam yeni metni izler veya hiç kaymaz; yarısı kayamaz.
        (SENTENCE, b"[(One mark then more)] TJ", True),
        (SENTENCE, b"[(One mark) %d ( then more)] TJ", True),
        (SENTENCE, b"[(One mark then) %d ( more)] TJ", False),
        (SENTENCE, b"[(One mark th) %d (en more)] TJ", False),
        (SENTENCE, b"[(One mark) 500 ( then more)] TJ", False),
        # Sütun da sayılabilecek aralıkta metin iki türlü de sürebilir.
        (WIDE_SPACE, b"[(One mark then) -200 ( more)] TJ", True),
        (WIDE_SPACE, b"[(One mark then) %d -200 ( more)] TJ", True),
        (WIDE_SPACE, b"[(One mark th) %d (en) -200 ( more)] TJ", False),
        # Cümledeki üç nokta kelimenin parçasıdır.
        (ELLIPSIS, b"[(One mark... then more)] TJ", True),
        (ELLIPSIS, b"[(One mark) %d (... then more)] TJ", False),
        # Sütun, etiket ve tutar kayamaz.
        (WEIGHT, b"[(One mark) %d ( then 12 kg)] TJ", True),
        (WEIGHT, b"[(One mark then 12 kg)] TJ", False),
        (COLUMNS, b"[(One mark) %d -4000 (then more)] TJ", True),
        (COLUMNS, b"[(One mark) -4000 (then more)] TJ", False),
        (LABEL, b"[(One mark:) %d ( then more)] TJ", True),
        (LABEL, b"[(One mark: then more)] TJ", False),
        (AMOUNT, b"[(One mark) %d ( 12,50)] TJ", True),
        (AMOUNT, b"[(One mark 12,50)] TJ", False),
        # Kelimenin kalanı geride kalamaz.
        (SUFFIX, b"[(One marks)] TJ", True),
        (SUFFIX, b"[(One mark) %d (s)] TJ", False),
        # Seçilmeyen harf değişmiş veya kaybolmuş.
        (SENTENCE, b"[(Ona mark then more)] TJ", False),
        (SENTENCE, b"[(One mark then mor)] TJ", False),
        (SENTENCE, b"[(On) -50 (e mark then more)] TJ", False),
    ],
)
def test_letters_of_the_same_command_move_only_as_allowed(
    tmp_path, command, written, accepted
):
    # Helvetica genişlikleri: "target" - "mark", bin birimde.
    change = (278 + 556 + 333 + 556 + 556 + 278) - (833 + 556 + 333 + 500)

    if b"%d" in written:
        written = written % -change

    reason = refusal(
        tmp_path,
        ORIGINAL.replace(b"(Target) Tj", written),
        "mark",
        original=ORIGINAL.replace(b"(Target) Tj", command),
        chosen="target",
    )

    assert (reason is None) is accepted


def make_bold(pdf, page):
    """Sayfanın ikinci, kalın fontu."""
    page.Resources.Font.F2 = core_font("Helvetica-Bold")


@pytest.mark.parametrize("policy", FontPolicy)
def test_another_page_font_is_refused(tmp_path, policy):
    content = replaced(b" /F2 14 Tf [(Result)] TJ /F1 14 Tf ")

    assert (
        refusal(
            tmp_path,
            content,
            policy=policy,
            change=make_bold,
            source_change=make_bold,
        )
        is Reason.INVALID_OUTPUT
    )


def add_substitute(pdf, page, damage=None):
    font = EmbeddedFont(pdf, "Result").object

    if damage:
        damage(pdf, font.DescendantFonts[0])

    page.Resources.Font.S1 = font


def turn_letters(pdf, descendant):
    """Metin aynı okunur, çizilen harfler kayar."""
    codes = b"".join(
        (code + 1).to_bytes(2, "big") for code in range(LETTER_COUNT)
    )
    descendant.CIDToGIDMap = pdf.make_stream(codes)


def substitute_result(tmp_path, policy, damage=None):
    with pikepdf.new() as pdf:
        shown = EmbeddedFont(pdf, "Result").show("Result")

    shown = b"[%s] TJ" % shown.removesuffix(b" Tj")

    return refusal(
        tmp_path,
        replaced(b" /S1 14 Tf " + shown + b" /F1 14 Tf "),
        policy=policy,
        change=lambda pdf, page: add_substitute(pdf, page, damage),
    )


def test_a_substitute_font_needs_permission(tmp_path):
    assert substitute_result(tmp_path, FontPolicy.ALLOW_SUBSTITUTE) is None
    assert (
        substitute_result(tmp_path, FontPolicy.KEEP_ORIGINAL)
        is Reason.INVALID_OUTPUT
    )


def test_a_substitute_font_drawing_other_letters_is_refused(tmp_path):
    assert (
        substitute_result(
            tmp_path, FontPolicy.ALLOW_SUBSTITUTE, turn_letters
        )
        is Reason.INVALID_OUTPUT
    )


def set_crop(pdf, page):
    page.CropBox = Array([0, 0, 500, 700])


def add_link(pdf, page):
    page.Annots = Array(
        [
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Square,
                Rect=Array([55, 640, 200, 670]),
                C=Array([1, 0, 0]),
            )
        ]
    )


@pytest.mark.parametrize(
    "options",
    [
        {"form": b"0.6 g 300 300 100 100 re f"},
        {"font": "Times-Roman"},
        {"change": set_crop},
        {"change": add_link},
    ],
    ids=["form", "font", "page box", "annotation"],
)
def test_changed_surroundings_are_refused(tmp_path, options):
    assert refusal(tmp_path, replaced(b" [(Result)] TJ "), **options) is not None


def test_unreadable_output_is_refused(tmp_path):
    before, after = tmp_path / "before.pdf", tmp_path / "after.pdf"
    write(before, ORIGINAL)
    after.write_bytes(before.read_bytes()[:400])

    with OpenedDocument.open(
        before, allow_encrypted=False, allow_signed=False
    ) as document:
        glyphs = read_page_content(document, document.page_reference(0)).glyphs

    with pytest.raises(EditRefusedError) as refused:
        check_text_edit(
            before,
            after,
            glyphs[6:12],
            "Result",
            FontPolicy.KEEP_ORIGINAL,
            TextFormat(),
            check_cancelled=lambda: None,
        )

    assert refused.value.reasons == {Reason.INVALID_OUTPUT}
