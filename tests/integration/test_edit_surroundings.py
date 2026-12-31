"""Yeni metnin çevresine sığmadığı veya görünmediği düzenlemeler."""

import pytest
from editing_samples import (
    add_page,
    content_bytes,
    core_font,
    find,
    open_session,
    write_document,
)
from pikepdf import Array, Dictionary, Name

from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.infrastructure.pdf.editing import working_document

_LEFT, _BASELINE, _SIZE = 60, 700, 14


def _text(text, x=_LEFT, size=_SIZE):
    return f"BT /F1 {size} Tf {x} {_BASELINE} Td ({text}) Tj ET\n".encode()


def _document(path, *parts, note=None):
    def build(pdf):
        page = add_page(pdf, b"".join(parts), F1=core_font())

        if note is not None:
            page.Annots = Array(
                [
                    Dictionary(
                        Type=Name.Annot, Subtype=Name.Stamp, Rect=Array(note)
                    )
                ]
            )

    return write_document(path, build)


# Helvetica 14 puntoda "kedi" 26,45 punto, "i" 3,11 punto genişliğindedir.
_NEXT_WORD = _text("sonra", _LEFT + 33)
_CLIP = b"50 690 40 30 re W n\n"
_LINE = b"1 w 95 690 m 95 720 l S\n"
_SHADOW = b"0.5 g 61.5 699 1.3 10.1 re f 0 g\n"


@pytest.mark.parametrize(
    ("parts", "note", "old", "new", "reason"),
    [
        ((_text("kedi"), _NEXT_WORD), None, "kedi", "kedicikler", "text_overlap"),
        ((_text("kedi"), _NEXT_WORD), None, "kedi", "kediii", "words_merged"),
        (
            (_text("ke"), _text("di", _LEFT + 14.79)),
            None,
            "ke",
            "i",
            "word_split",
        ),
        ((_text("kedi"), _LINE), None, "kedi", "kedicikler", "drawing_overlap"),
        (
            (_text("kedi"),),
            [95, 690, 200, 720],
            "kedi",
            "kedicikler",
            "under_annotation",
        ),
        ((_CLIP, _text("kedi")), None, "kedi", "kedicikler", "hidden_result"),
        ((_SHADOW, _text("l")), None, "l", "o", "old_text_trace"),
        ((_text("kedi", size=2),), None, "kedi", "kuzu", "too_small_to_verify"),
    ],
)
def test_text_that_does_not_fit_its_surroundings_is_refused(
    tmp_path, parts, note, old, new, reason
):
    source = _document(tmp_path / "a.pdf", *parts, note=note)

    with open_session(source) as session:
        with pytest.raises(EditRefusedError) as error:
            session.replace(find(session, old), new)

        assert EditRefusalReason(reason) in error.value.reasons
        assert not session.can_undo
        session.save_as(tmp_path / "b.pdf")

    assert content_bytes(tmp_path / "b.pdf") == content_bytes(source)


@pytest.mark.parametrize(
    ("parts", "note"),
    [
        ((_text("kedi"), _NEXT_WORD), None),
        ((_text("kedi"), _LINE), None),
        ((_text("kedi"),), [95, 690, 200, 720]),
        ((_CLIP, _text("kedi")), None),
    ],
)
def test_text_that_fits_the_same_surroundings_is_accepted(
    tmp_path, parts, note
):
    source = _document(tmp_path / "a.pdf", *parts, note=note)

    with open_session(source) as session:
        session.replace(find(session, "kedi"), "kuzu")
        assert session.can_undo


def test_an_edit_beyond_the_memory_budget_is_refused(tmp_path, monkeypatch):
    source = _document(tmp_path / "a.pdf", _text("kedi"))

    with open_session(source) as session:
        session.replace(find(session, "kedi"), "kuzu")
        monkeypatch.setattr(working_document, "_NEW_OBJECT_BYTES", 1)

        with pytest.raises(EditRefusedError) as error:
            session.replace(find(session, "kuzu"), "kedi")

        assert error.value.reasons == {EditRefusalReason.SESSION_FULL}
        assert find(session, "kuzu")
        assert session.undo() is not None
        assert find(session, "kedi")
