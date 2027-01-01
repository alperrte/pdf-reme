"""Düzenleyicinin sayfa kökeni ve neden metinleri."""

import json
from pathlib import Path
from uuid import uuid4

import pytest

from pdf_reme.application.editing.pages import (
    PageEditReason,
    PageKind,
    PageOrigin,
    SessionPage,
)
from pdf_reme.application.editing.refusal import EditRefusalReason
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Box
from pdf_reme.domain.document.page_geometry import PageGeometry
from pdf_reme.domain.document.refusal import DocumentRefusalReason
from pdf_reme.domain.document.source import PageReference
from pdf_reme.presentation import i18n
from pdf_reme.presentation.editor.document_state import position_note
from pdf_reme.presentation.editor.messages import (
    image_refusal_key,
    refusal_key,
)

TRANSLATIONS = (
    Path(i18n.__file__).parents[1] / "resources" / "translations"
)


@pytest.fixture(scope="module", params=("tr", "en"))
def texts(request):
    path = TRANSLATIONS / f"{request.param}.json"

    return json.loads(path.read_text(encoding="utf-8"))


def page(kind, number=None):
    box = Box(0, 0, 600, 800)

    return SessionPage(
        1,
        PageOrigin(kind, number),
        PageReference(uuid4(), 0),
        PageGeometry(box, box, 0),
        False,
        None,
    )


@pytest.mark.parametrize(
    ("shown", "position", "note"),
    [
        (page(PageKind.ORIGINAL, 3), 2, None),
        (page(PageKind.ORIGINAL, 3), 0, ("edit.origin.original", "3")),
        (page(PageKind.DUPLICATE, 3), 2, ("edit.origin.duplicate", "3")),
        (page(PageKind.INSERTED, 1), 0, ("edit.origin.inserted", "1")),
        (page(PageKind.BLANK), 0, ("edit.origin.blank", "")),
    ],
)
def test_only_pages_out_of_place_tell_where_they_come_from(
    shown, position, note
):
    assert position_note(shown, position) == note


@pytest.mark.parametrize("kind", PageKind)
def test_every_origin_has_a_text(kind, texts):
    assert texts[f"edit.origin.{kind.value}"]


@pytest.mark.parametrize(
    "reason", [*EditRefusalReason, *EditabilityReason], ids=lambda one: one.name
)
def test_every_refusal_is_explained(reason, texts):
    assert texts[refusal_key(frozenset({reason}))]
    assert texts[image_refusal_key(frozenset({reason}))]


def test_every_page_and_document_problem_is_explained(texts):
    for reason in PageEditReason:
        assert texts[f"edit.page_error.{reason.value}"]

    for reason in DocumentRefusalReason:
        assert texts[f"edit.document.{reason.value}"]


def test_reason_the_user_can_fix_is_told_first():
    reasons = frozenset(
        {EditRefusalReason.DOCUMENT_CHANGED, EditRefusalReason.TEXT_OVERLAP}
    )

    assert refusal_key(reasons) == "edit.refusal.text_overlap"
