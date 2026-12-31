"""Düzenlemenin sonucunu denetleyen bağımsız okuma."""

import pytest

from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.infrastructure.pdf.editing.page_view import PageView
from pdf_reme.infrastructure.pdf.editing.qt_text import qt_has_text_at
from tests.integration.editing_samples import (
    find,
    open_session,
    page_text,
    text_page,
    write_document,
)

ROTATIONS = (0, 90, 180, 270)


@pytest.mark.parametrize("rotation", ROTATIONS)
@pytest.mark.parametrize("written", ["gztti", "değişti", "yeni"])
def test_a_word_can_change_its_font_on_a_rotated_page(
    tmp_path, rotation, written
):
    path = write_document(
        tmp_path / "source.pdf",
        text_page("ıdurk kelime hdğjpe", rotation=rotation),
    )

    with open_session(path) as session:
        session.replace(
            find(session, "kelime"),
            written,
            policy=FontPolicy.ALLOW_SUBSTITUTE,
        )

        assert page_text(session).split() == ["ıdurk", written, "hdğjpe"]


@pytest.mark.parametrize("rotation", ROTATIONS)
def test_text_is_only_found_where_it_stands(tmp_path, rotation):
    path = write_document(
        tmp_path / "source.pdf",
        text_page("bir iki bir", "iki bir iki", rotation=rotation),
    )

    with PageView.open(path, lambda: None) as view:
        glyphs = view.content.glyphs
        read = "".join(glyph.text for glyph in glyphs)

        def found(text, start, length):
            first, last = view.quads(
                (glyphs[start], glyphs[start + length - 1])
            )

            return qt_has_text_at(path, text, first, last, view.size)

        assert read.startswith("bir iki bir")
        assert found("bir", 0, 3)
        assert found("bir", 8, 3)
        assert found("iki bir", 4, 7)
        assert not found("bir", 4, 3)
        assert not found("iki", 0, 3)
        assert not found("bir", 0, 7)
        assert not found("yok", 0, 3)
