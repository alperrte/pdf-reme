"""Okuma sonucu: eksik okuma tam sayılmaz, sayfalar karışmaz."""

from uuid import uuid4

import pytest

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Box, Matrix
from pdf_reme.domain.document.occurrences import ImageOccurrence
from pdf_reme.domain.document.page_content import (
    ContentIssue,
    ContentIssueKind,
    PageContent,
    UnresolvedText,
)
from pdf_reme.domain.document.page_geometry import PageGeometry
from pdf_reme.domain.document.source import (
    ContentSpan,
    PageReference,
    SourceReference,
    StreamPosition,
)
from pdf_reme.domain.document.values import DocumentValueError

DOCUMENT = uuid4()
PAGE = PageReference(DOCUMENT, 0)
PAGE_BOX = Box(0, 0, 100, 100)
GEOMETRY = PageGeometry(PAGE_BOX, PAGE_BOX)
SPAN = ContentSpan(StreamPosition(0, 0), StreamPosition(0, 5))
SOURCE = SourceReference(PAGE, (), 0, SPAN)
UNKNOWN = frozenset({EditabilityReason.UNKNOWN_CHARACTER})


def image(page=PAGE):
    return ImageOccurrence(
        SourceReference(page, (), 0, SPAN), None, Matrix.identity()
    )


def test_page_without_issues_is_complete():
    assert PageContent(PAGE, GEOMETRY, images=(image(),)).is_complete


@pytest.mark.parametrize("kind", list(ContentIssueKind))
def test_any_issue_makes_the_page_incomplete(kind):
    content = PageContent(PAGE, GEOMETRY, issues=(ContentIssue(kind, None),))

    assert not content.is_complete


@pytest.mark.parametrize(
    "other",
    [PageReference(DOCUMENT, 1), PageReference(uuid4(), 0)],
    ids=["another page", "another document"],
)
def test_objects_of_another_page_are_refused(other):
    with pytest.raises(DocumentValueError):
        PageContent(PAGE, GEOMETRY, images=(image(other),))


@pytest.mark.parametrize(
    "change",
    [
        {"glyphs": [image()]},
        {"glyphs": (image(),)},
        {"images": None},
        {"issues": (ContentIssueKind.DAMAGED_CONTENT,)},
        {"geometry": PAGE_BOX},
        {"page": 0},
    ],
    ids=lambda change: "-".join(change),
)
def test_values_of_another_type_are_refused(change):
    with pytest.raises(DocumentValueError):
        PageContent(**{"page": PAGE, "geometry": GEOMETRY, **change})


@pytest.mark.parametrize("reasons", [frozenset(), {"x"}, frozenset({"x"})])
def test_unresolved_text_states_why(reasons):
    with pytest.raises(DocumentValueError):
        UnresolvedText(SOURCE, reasons)


def test_unresolved_text_needs_its_command():
    with pytest.raises(DocumentValueError):
        UnresolvedText(None, UNKNOWN)


@pytest.mark.parametrize("count", [0, -1, 1.0, True])
def test_issue_count_is_a_positive_whole_number(count):
    with pytest.raises(DocumentValueError):
        ContentIssue(ContentIssueKind.DAMAGED_CONTENT, SOURCE, count)


@pytest.mark.parametrize(
    ("kind", "source"),
    [("damaged_content", None), (ContentIssueKind.DAMAGED_CONTENT, 3)],
)
def test_issue_refuses_values_of_another_type(kind, source):
    with pytest.raises(DocumentValueError):
        ContentIssue(kind, source)
