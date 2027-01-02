"""Oturumun gerçek PDF üzerindeki baştan sona davranışı."""

import random
import shutil

import pikepdf
import pytest
from editing_samples import (
    EmbeddedFont,
    add_page,
    content_bytes,
    core_font,
    find,
    make_form,
    open_session,
    page_text,
    text_page,
    write_document,
)
from pikepdf import Array, Dictionary
from pypdf import PdfReader

from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.application.editing.pages import HistoryStep
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.application.editing.session import SessionBusyError
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Point
from pdf_reme.domain.document.refusal import DocumentRefusedError
from pdf_reme.domain.document.selection import TextSelection
from pdf_reme.domain.document.source import StaleReferenceError
from pdf_reme.infrastructure.pdf.editing import pdf_document_editor
from pdf_reme.infrastructure.pdf.editing.save_check import check_saved_output

_SUBSTITUTE = FontPolicy.ALLOW_SUBSTITUTE


class _Cancelled(Exception):
    pass


def _cancel_after(calls):
    remaining = calls

    def check():
        nonlocal remaining
        remaining -= 1

        if remaining < 0:
            raise _Cancelled

    return check


def _read(path, page=0):
    return PdfReader(path).pages[page].extract_text()


def _save(session, path):
    session.save_as(path)

    return path


@pytest.fixture
def source(tmp_path):
    return write_document(
        tmp_path / "kaynak.pdf",
        text_page(
            "Doğuş Üniversitesi Rektörlüğü",
            "Bu satır değişmemelidir.",
            "tekrar tekrar tekrar tekrar",
            "tekrar tekrar tekrar tekrar",
        ),
        text_page("İkinci sayfa metni", "Toplam 12.500,00 lira"),
    )


def test_a_word_is_selected_replaced_saved_and_restored(source, tmp_path):
    digest = source.read_bytes()

    with open_session(source) as session:
        page = session.page(0)
        first = page.layout.lines[0].glyphs[1]
        box = page.layout.selection_box(TextSelection((first,)))[0]
        middle = Point(
            (box.left + box.right) / 2, (box.bottom + box.top) / 2
        )
        word = page.layout.word_at(middle)
        assert word.text == "Doğuş"

        result = session.replace(word, "Dolu")
        assert result.substitute_fonts == ()
        assert result.page.revision == 1
        edited = _save(session, tmp_path / "yeni.pdf")
        assert not session.has_unsaved_changes

        assert session.undo() == HistoryStep((0,), order_changed=False)
        assert session.describe(0).reference.revision == 2
        assert session.has_unsaved_changes
        restored = _save(session, tmp_path / "geri.pdf")

    assert source.read_bytes() == digest
    assert "Dolu Üniversitesi Rektörlüğü" in _read(edited)
    assert "Doğuş" not in _read(edited)
    assert content_bytes(edited)[1] == content_bytes(source)[1]
    assert content_bytes(restored) == content_bytes(source)


@pytest.mark.parametrize(
    "text",
    [
        "İstanbul Teknik Üniversitesi",
        "Doğuş Üniversitesi",
        "Öğrenci İşleri Müdürlüğü",
        "Türkiye Cumhuriyeti",
        "Çağrı ŞİMŞEK",
        "İIıi",
        "1.250,75 ₺",
    ],
)
@pytest.mark.parametrize("font", ["embedded", "core"])
def test_turkish_text_is_written_and_read_back(tmp_path, text, font):
    def build(pdf):
        if font == "core":
            add_page(
                pdf,
                b"BT /F1 14 Tf 60 740 Td (Eski metin) Tj ET",
                F1=core_font(),
            )
        else:
            text_page("Eski metin")(pdf)

    path = write_document(tmp_path / "a.pdf", build)

    with open_session(path) as session:
        session.replace(find(session, "Eski metin"), text, policy=_SUBSTITUTE)
        assert page_text(session) == text
        saved = _save(session, tmp_path / "b.pdf")

    assert _read(saved).strip() == text


def test_decomposed_text_is_written_as_single_letters(source):
    with open_session(source) as session:
        session.replace(
            find(session, "Doğuş"), "Dog\u0306us\u0327u", policy=_SUBSTITUTE
        )

        assert find(session, "Doğuşu")


@pytest.mark.parametrize("occurrence", range(8))
def test_only_the_chosen_repetition_changes(source, tmp_path, occurrence):
    with open_session(source) as session:
        session.replace(
            find(session, "tekrar", occurrence=occurrence), "karter"
        )
        words = [
            word.text
            for line in session.page(0).layout.lines[2:]
            for word in line.words
        ]
        saved = _save(session, tmp_path / "b.pdf")

    assert words == [
        "karter" if at == occurrence else "tekrar" for at in range(8)
    ]
    assert _read(saved).split().count("karter") == 1


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_a_turned_page_is_edited_where_it_is_seen(tmp_path, rotation):
    path = write_document(
        tmp_path / "a.pdf", text_page("Doğuş Rektörlüğü", rotation=rotation)
    )

    with open_session(path) as session:
        session.replace(find(session, "Doğuş"), "Dolu")
        saved = _save(session, tmp_path / "b.pdf")

    assert "Dolu Rektörlüğü" in _read(saved)


def test_a_selection_over_several_commands_becomes_one_text(tmp_path):
    def build(pdf):
        font = EmbeddedFont(pdf, "abcçdefgğ ")
        add_page(
            pdf,
            b"BT /F1 14 Tf 60 740 Td " + font.show("abc") + b" ",
            font.show("ede") + b" " + font.show("fg ab") + b" ET",
            F1=font.object,
        )

    path = write_document(tmp_path / "a.pdf", build)

    with open_session(path) as session:
        session.replace(find(session, "abcedefg"), "gfed")
        assert page_text(session).split() == ["gfed", "ab"]
        session.undo()
        saved = _save(session, tmp_path / "b.pdf")

    assert content_bytes(saved) == content_bytes(path)


@pytest.mark.parametrize("separator", [b"", b" ", b"  \n", b"\n0 Tc\n"])
@pytest.mark.parametrize("text", ["drow", "wo", ""])
def test_a_word_drawn_letter_by_letter_is_edited(tmp_path, separator, text):
    path = write_document(
        tmp_path / "a.pdf",
        lambda pdf: add_page(
            pdf,
            b"BT /F1 14 Tf 60 740 Td (one ) Tj "
            + separator.join(b"(%c) Tj" % letter for letter in b"word")
            + b" ( here) Tj ET",
            F1=core_font(),
        ),
    )

    with open_session(path) as session:
        session.replace(find(session, "word"), text)
        saved = _save(session, tmp_path / "b.pdf")

    shown = PdfReader(saved).pages[0].extract_text().split()
    assert shown == ["one", *text.split(), "here"]


def _price_page(pdf):
    """Para simgesi, gerçek belgelerdeki gibi ayrı bir fontla yazılmış."""
    digits, lira = EmbeddedFont(pdf, "0123456789., "), EmbeddedFont(pdf, "₺")
    add_page(
        pdf,
        b"BT /F1 12 Tf 60 740 Td " + digits.show("12.500,00 ")
        + b" /F2 12 Tf " + lira.show("₺")
        + b" ET BT /F1 12 Tf 60 700 Td " + digits.show("1234567890.,") + b" ET",
        F1=digits.object,
        F2=lira.object,
    )  # fmt: skip


@pytest.mark.parametrize("text", ["15.750,00 ₺", "₺ 9,00", "3 ₺ 4 ₺"])
def test_a_symbol_from_another_font_keeps_its_font(tmp_path, text):
    path = write_document(tmp_path / "a.pdf", _price_page)

    with open_session(path) as session:
        result = session.replace(find(session, "12.500,00 ₺"), text)
        saved = _save(session, tmp_path / "b.pdf")
        session.undo()

        with pytest.raises(EditRefusedError) as caught:
            session.replace(find(session, "12.500,00 ₺"), "15 €")

    assert result.substitute_fonts == ()
    assert PdfReader(saved).pages[0].extract_text().startswith(text)
    assert caught.value.reasons == {EditRefusalReason.FONT_CHANGE_REQUIRED}


def _shared_forms(pdf):
    """Aynı form ilk sayfada iç içe iki kez, ikinci sayfada bir kez."""
    font = core_font()
    inner = make_form(
        pdf,
        b"BT /F1 14 Tf 60 0 Td (ortak metin) Tj ET",
        BBox=Array([0, -20, 400, 40]),
        Resources=Dictionary(Font=Dictionary(F1=font)),
    )
    outer = make_form(
        pdf,
        b"q 1 0 0 1 0 700 cm /In Do Q q 1 0 0 1 0 600 cm /In Do Q",
        Resources=Dictionary(XObject=Dictionary(In=inner)),
    )
    add_page(pdf, b"/Out Do", xobjects={"Out": outer})
    add_page(
        pdf, b"q 1 0 0 1 0 500 cm /In Do Q /Out Do",
        xobjects={"In": inner, "Out": outer},
    )  # fmt: skip


def test_only_the_selected_use_of_a_shared_form_changes(tmp_path):
    path = write_document(tmp_path / "a.pdf", _shared_forms)

    with open_session(path) as session:
        session.replace(find(session, "ortak", occurrence=1), "kotra")
        assert page_text(session).split("\n") == ["ortak metin", "kotra metin"]
        assert page_text(session, 1).split("\n") == ["ortak metin"] * 3
        saved = _save(session, tmp_path / "b.pdf")
        session.undo()
        restored = _save(session, tmp_path / "c.pdf")

    assert [_read(saved, page).count("ortak") for page in (0, 1)] == [1, 3]
    assert [_read(restored, page).count("ortak") for page in (0, 1)] == [2, 3]


def test_deleting_a_word_keeps_its_neighbours(source, tmp_path):
    with open_session(source) as session:
        before = session.page(0).content.glyphs
        chosen = find(session, "tekrar", occurrence=3)
        session.delete(chosen)
        after = session.page(0).content.glyphs
        saved = _save(session, tmp_path / "b.pdf")

    left = [glyph for glyph in before if glyph not in chosen.glyphs]
    assert [(glyph.text, glyph.origin) for glyph in after] == [
        (glyph.text, pytest.approx(glyph.origin)) for glyph in left
    ]
    assert _read(saved).split().count("tekrar") == 7


def test_several_pages_are_edited_in_one_session(source, tmp_path):
    with open_session(source) as session:
        session.replace(find(session, "Rektörlüğü"), "Rektörü")
        session.replace(find(session, "satır"), "sıra")
        session.replace(find(session, "12.500,00", page=1), "15.750,00",
                        policy=_SUBSTITUTE)  # fmt: skip
        session.delete(find(session, "metni", page=1))
        saved = _save(session, tmp_path / "b.pdf")

        for _ in range(4):
            session.undo()

        assert not session.can_undo
        restored = _save(session, tmp_path / "c.pdf")

    assert "Rektörü" in _read(saved)
    assert "Bu sıra" in _read(saved)
    assert "15.750,00" in _read(saved, 1)
    assert "metni" not in _read(saved, 1)
    assert content_bytes(restored) == content_bytes(source)


def test_random_histories_always_return_to_known_states(source, tmp_path):
    choice = random.Random(7)

    with open_session(source) as session:
        # Her adımda belgenin o anki hali; geçmişin bağımsız modeli.
        states, at = [_state(session)], 0
        revisions = [0, 0]

        for _ in range(60):
            action = choice.choice(["edit", "edit", "undo", "redo"])

            if action == "undo":
                changed = session.undo()
                assert (changed is None) == (at == 0)
                at = max(at - 1, 0)
            elif action == "redo":
                changed = session.redo()
                assert (changed is None) == (at == len(states) - 1)
                at = min(at + 1, len(states) - 1)
            else:
                page = choice.randrange(2)
                word = choice.choice(session.page(page).layout.words)
                letters = [*word.text]
                choice.shuffle(letters)

                try:
                    changed = session.replace(
                        TextSelection(word.glyphs), "".join(letters)
                    ).page
                except EditRefusedError:
                    changed = None
                else:
                    states[at + 1 :] = [_state(session)]
                    at += 1

            assert _state(session) == states[at]
            assert session.can_undo == (at > 0)
            assert session.can_redo == (at < len(states) - 1)

            if isinstance(changed, HistoryStep):
                (number,) = changed.pages
                assert not changed.order_changed
                changed = session.describe(number).reference

            if changed is not None:
                assert changed.revision == revisions[changed.index] + 1
                revisions[changed.index] += 1

        assert len(states) > 5

        while session.can_undo:
            session.undo()

        saved = _save(session, tmp_path / "b.pdf")

    assert content_bytes(saved) == content_bytes(source)
    assert _resources(saved) == _resources(source)


def _state(session):
    return [
        [
            (glyph.text, glyph.origin, glyph.style.font.name)
            for glyph in session.page(page).content.glyphs
        ]
        for page in range(session.page_count)
    ]


def _resources(path):
    with pikepdf.open(path) as pdf:
        return [
            {
                name: font.DescendantFonts[0].W.unparse(resolved=True)
                for name, font in page.obj.Resources.Font.items()
            }
            for page in pdf.pages
        ]


def test_cancelling_at_any_moment_changes_nothing(source, tmp_path):
    with open_session(source) as session:
        word = find(session, "Doğuş")
        before = _state(session)
        cancelled = 0

        while True:
            try:
                session.replace(
                    word, "Dolu", check_cancelled=_cancel_after(cancelled)
                )
            except _Cancelled:
                cancelled += 1
                assert _state(session) == before
                assert not session.can_undo
            else:
                break

        assert cancelled > 3
        saves = 0

        while True:
            target = tmp_path / "kayıt" / "b.pdf"
            target.parent.mkdir(exist_ok=True)

            try:
                session.save_as(target, check_cancelled=_cancel_after(saves))
            except _Cancelled:
                saves += 1
                assert not any(target.parent.iterdir())
                assert session.has_unsaved_changes
            else:
                break

        assert saves > 1
        assert "Dolu" in _read(target)


@pytest.mark.parametrize(
    "start",
    [
        lambda session, _: session.undo(),
        lambda session, _: session.redo(),
        lambda session, _: session.page(1),
        lambda session, _: session.discard_changes(),
        lambda session, _: session.close(),
        lambda session, target: session.save_as(target),
    ],
    ids=["undo", "redo", "page", "discard", "close", "save"],
)
def test_an_operation_cannot_start_inside_another(source, tmp_path, start):
    refused = []

    with open_session(source) as session:
        session.replace(find(session, "Bu satır"), "Bu")
        before = _state(session)
        word = find(session, "değişmemelidir")

        def check():
            with pytest.raises(SessionBusyError):
                start(session, tmp_path / "ara.pdf")

            refused.append(True)

        session.replace(word, "değişmelidir", check_cancelled=check)
        assert refused
        assert not (tmp_path / "ara.pdf").exists()
        session.undo()
        assert _state(session) == before


def test_closing_forgets_the_history(source):
    session = open_session(source)
    session.replace(find(session, "Bu satır"), "Bu")
    session.close()

    assert not session.can_undo
    assert not session.has_unsaved_changes


def test_a_failed_write_leaves_no_file(source, tmp_path, monkeypatch):
    folder = tmp_path / "hedef"
    folder.mkdir()

    with open_session(source) as session:
        session.replace(find(session, "Doğuş"), "Dolu")

        def disk_full(self, target, **_):
            target.write_bytes(b"%PDF-1.7 yarim")
            raise OSError(28, "No space left on device")

        with monkeypatch.context() as patch:
            patch.setattr(pikepdf.Pdf, "save", disk_full)

            with pytest.raises(OSError):
                session.save_as(folder / "b.pdf")

        assert not any(folder.iterdir())
        assert session.has_unsaved_changes
        assert "Dolu" in _read(_save(session, folder / "b.pdf"))


def test_a_file_changed_after_its_check_is_not_published(
    source, tmp_path, monkeypatch
):
    target = tmp_path / "yeni.pdf"

    def check_then_damage(original, candidate, *args, **options):
        check_saved_output(original, candidate, *args, **options)
        candidate.write_bytes(candidate.read_bytes() + b"\n% ek")

    monkeypatch.setattr(
        pdf_document_editor, "check_saved_output", check_then_damage
    )

    with open_session(source) as session:
        session.replace(find(session, "Doğuş"), "Dolu")

        with pytest.raises(CompressionError):
            session.save_as(target)

        assert not target.exists()
        assert session.has_unsaved_changes


def test_existing_files_are_never_overwritten(source, tmp_path):
    other = tmp_path / "başka.pdf"
    other.write_bytes(b"dokunma")
    original = source.read_bytes()

    with open_session(source) as session:
        session.replace(find(session, "Doğuş"), "Dolu")

        for target in (source, other):
            with pytest.raises(FileExistsError):
                session.save_as(target)

    assert source.read_bytes() == original
    assert other.read_bytes() == b"dokunma"


def test_a_changed_source_stops_edits_and_saving(source, tmp_path):
    with open_session(source) as session:
        session.replace(find(session, "Doğuş"), "Dolu")
        word = find(session, "satır")
        source.write_bytes(source.read_bytes() + b"\n")

        for use in (
            lambda: session.replace(word, "sıra"),
            lambda: session.save_as(tmp_path / "b.pdf"),
            session.undo,
        ):
            with pytest.raises(DocumentRefusedError):
                use()

    assert not (tmp_path / "b.pdf").exists()


def test_old_and_foreign_selections_are_refused(source, tmp_path):
    copy = tmp_path / "kopya.pdf"
    shutil.copy(source, copy)

    with open_session(source) as session, open_session(copy) as other:
        old = find(session, "satır")
        foreign = find(other, "Doğuş")
        session.replace(find(session, "Doğuş"), "Dolu")

        for selection in (old, foreign):
            with pytest.raises(StaleReferenceError):
                session.replace(selection, "sıra")

        # Geri alma eski içeriği döndürür, eski sürümü değil.
        session.undo()

        with pytest.raises(StaleReferenceError):
            session.replace(old, "sıra")

        assert session.replace(find(session, "satır"), "sıra")


def test_a_new_edit_forgets_what_was_undone(source):
    with open_session(source) as session:
        session.replace(find(session, "Doğuş"), "Dolu")
        session.undo()
        assert session.can_redo
        session.replace(find(session, "satır"), "sıra")

        assert not session.can_redo
        assert session.redo() is None


def test_discarding_returns_to_the_source(source, tmp_path):
    with open_session(source) as session:
        session.replace(find(session, "Doğuş"), "Dolu")
        session.replace(find(session, "metni", page=1), "temin")
        session.discard_changes()

        assert not session.can_undo
        assert not session.has_unsaved_changes
        saved = _save(session, tmp_path / "b.pdf")

    assert content_bytes(saved) == content_bytes(source)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Doğuş", EditRefusalReason.NO_CHANGE),
        ("iki\nsatır", EditRefusalReason.CONTROL_CHARACTER),
        ("漢字", EditRefusalReason.FONT_NOT_EMBEDDABLE),
        ("Doğuş " * 40, EditRefusalReason.OUTSIDE_VISIBLE_AREA),
    ],
)
def test_impossible_edits_are_refused_with_their_reason(source, text, reason):
    with open_session(source) as session:
        before = _state(session)

        with pytest.raises(EditRefusedError) as error:
            session.replace(
                find(session, "Doğuş"), text.strip(" "), policy=_SUBSTITUTE
            )

        assert reason in error.value.reasons
        assert _state(session) == before
        assert not session.can_undo


def test_a_font_change_needs_permission(tmp_path):
    path = write_document(
        tmp_path / "a.pdf",
        lambda pdf: add_page(
            pdf, b"BT /F1 14 Tf 60 740 Td (Eski) Tj ET", F1=core_font()
        ),
    )

    with open_session(path) as session:
        word = find(session, "Eski")

        with pytest.raises(EditRefusedError) as error:
            session.replace(word, "Şişli")

        assert error.value.reasons == {EditRefusalReason.FONT_CHANGE_REQUIRED}
        result = session.replace(word, "Şişli", policy=_SUBSTITUTE)

    assert result.original_font == "Helvetica"
    assert result.substitute_fonts
    assert not result.lost_italic


def test_a_lost_slant_is_reported(tmp_path):
    path = write_document(
        tmp_path / "a.pdf",
        lambda pdf: add_page(
            pdf,
            b"BT /F1 14 Tf 60 740 Td (Eski) Tj ET",
            F1=core_font("Helvetica-Oblique"),
        ),
    )

    with open_session(path) as session:
        kept = session.replace(find(session, "Eski"), "Yeni")
        slanted = session.replace(
            find(session, "Yeni"), "Şişli", policy=_SUBSTITUTE
        )
        # Lira işareti yalnızca dik yedek fontta vardır.
        changed = session.replace(
            find(session, "Şişli"), "5 ₺", policy=_SUBSTITUTE
        )

    assert not kept.lost_italic
    assert slanted.substitute_fonts == ("LiberationSans-Italic",)
    assert not slanted.lost_italic
    assert changed.substitute_fonts == (
        "LiberationSans-Italic",
        "NotoSans-Regular",
    )
    assert changed.lost_italic


def test_a_hidden_copy_under_the_text_is_refused(tmp_path):
    line = b"BT /F1 14 Tf 60 740 Td (Kalin) Tj ET "
    path = write_document(
        tmp_path / "a.pdf",
        lambda pdf: add_page(pdf, line, line, F1=core_font()),
    )

    with open_session(path) as session:
        for text in ("", "Kan"):
            with pytest.raises(EditRefusedError) as error:
                session.replace(find(session, "Kalin"), text)

            assert error.value.reasons == {EditabilityReason.DUPLICATED_TEXT}


def test_encrypted_documents_are_refused(source, tmp_path):
    locked = tmp_path / "kilitli.pdf"

    with pikepdf.open(source) as pdf:
        pdf.save(locked, encryption=pikepdf.Encryption(owner="a", user=""))

    with pytest.raises(DocumentRefusedError):
        open_session(locked)


def test_searched_text_is_the_text_of_the_page(source):
    """Arama için okunan metin, ekrandaki sayfanınkiyle aynıdır ve
    düzenlemeden sonra yenilenir."""
    with open_session(source) as session:
        page_id = session.order[0]
        before = session.page_text(page_id)
        layout = session.page(page_id).layout

        assert before.text == layout.search_text.text
        assert before.is_complete
        # Bu kez bellekteki sayfadan gelir.
        assert session.page_text(page_id) == before

        session.replace(find(session, "değişmemelidir"), "değişti")
        after = session.page_text(page_id)
        assert "değişti" in after.text
        assert "değişmemelidir" not in after.text

        with pytest.raises(_Cancelled):
            session.page_text(
                session.order[1], check_cancelled=_cancel_after(0)
            )
