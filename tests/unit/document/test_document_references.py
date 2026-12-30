"""Kaynak ile kullanım, eski referans ile güncel referans karışmamalıdır."""

from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest

from pdf_reme.domain.document.geometry import Matrix, Point
from pdf_reme.domain.document.occurrences import (
    FormOccurrence,
    ImageOccurrence,
)
from pdf_reme.domain.document.source import (
    ContentSpan,
    ObjectId,
    PageReference,
    ResourceCategory,
    ResourceReference,
    SourceReference,
    StaleReferenceError,
    StreamPosition,
)
from pdf_reme.domain.document.values import DocumentValueError

PAGE = PageReference(uuid4(), 0)
SPAN = ContentSpan(StreamPosition(0, 10), StreamPosition(0, 14))

IMAGE_OBJECT = ObjectId(7)


def command(instruction, *form_path, page=PAGE, span=SPAN):
    return SourceReference(page, form_path, instruction, span)


def xobject(name="/Im0", *form_path, page=PAGE, object_id=IMAGE_OBJECT):
    return ResourceReference(
        page, form_path, ResourceCategory.XOBJECT, name, object_id
    )


def test_current_reference_is_accepted():
    PAGE.ensure_current(PageReference(PAGE.document_id, 0))


@pytest.mark.parametrize(
    "current",
    [
        PageReference(uuid4(), 0),
        PageReference(PAGE.document_id, 0, revision=1),
        PageReference(PAGE.document_id, 1),
    ],
    ids=["another document", "newer revision", "another page"],
)
def test_reference_is_not_silently_used_elsewhere(current):
    with pytest.raises(StaleReferenceError):
        PAGE.ensure_current(current)


def test_stale_reference_is_not_mistaken_for_a_damaged_pdf():
    from pdf_reme.infrastructure.pdf.pypdf_errors import PDF_READ_ERRORS

    assert not issubclass(StaleReferenceError, PDF_READ_ERRORS)


def test_span_end_is_exclusive():
    first = ContentSpan(StreamPosition(0, 0), StreamPosition(0, 4))
    second = ContentSpan(StreamPosition(0, 4), StreamPosition(0, 8))

    assert first.end == second.start


def test_command_at_the_end_of_a_stream_ends_in_that_stream():
    """10 baytlık 0. akışın son komutu ve 1. akışın ilk komutu."""
    last = ContentSpan(StreamPosition(0, 6), StreamPosition(0, 10))
    first = ContentSpan(StreamPosition(1, 0), StreamPosition(1, 4))

    assert last.end < first.start


def test_command_may_be_split_between_streams():
    ContentSpan(StreamPosition(0, 90), StreamPosition(2, 5))


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ((0, 5), (0, 5)),
        ((0, 6), (0, 5)),
        ((1, 0), (0, 50)),
        # Önceki akışın sonu yerine sonrakinin başı yazılmış.
        ((0, 5), (1, 0)),
        ((0, 5), (2, 0)),
    ],
)
def test_empty_or_reversed_span_is_refused(start, end):
    with pytest.raises(DocumentValueError):
        ContentSpan(StreamPosition(*start), StreamPosition(*end))


@pytest.mark.parametrize("value", [-1, 1.0, True, None])
def test_invalid_positions_are_refused(value):
    with pytest.raises(DocumentValueError):
        StreamPosition(value, 0)

    with pytest.raises(DocumentValueError):
        StreamPosition(0, value)

    with pytest.raises(DocumentValueError):
        PageReference(PAGE.document_id, value)

    with pytest.raises(DocumentValueError):
        command(value)

    with pytest.raises(DocumentValueError):
        command(0, value)


def test_mutable_form_path_cannot_enter_the_model():
    with pytest.raises(DocumentValueError):
        SourceReference(PAGE, [1, 2], 0, SPAN)


@pytest.mark.parametrize(
    "build",
    [
        lambda: ContentSpan(None, None),
        lambda: ContentSpan((0, 1), (0, 2)),
        lambda: SourceReference(None, (), 0, SPAN),
        lambda: SourceReference(PAGE, (), 0, [10, 14]),
        lambda: ResourceReference(
            None, (), ResourceCategory.FONT, "/F1", None
        ),
        lambda: ResourceReference(PAGE, (), "/Font", "/F1", None),
        lambda: xobject(None),
        lambda: xobject(b"/Im0"),
        lambda: xobject(object_id=7),
        lambda: ImageOccurrence(None, None, Matrix.identity()),
        lambda: ImageOccurrence(command(0), "/Im0", Matrix.identity()),
        lambda: ImageOccurrence(command(0), None, [1, 0, 0, 1, 0, 0]),
        lambda: ImageOccurrence(
            command(0), None, Matrix.identity(), is_doubtful=1
        ),
        lambda: FormOccurrence(None, xobject(), Matrix.identity()),
        lambda: FormOccurrence(command(0), None, Matrix.identity()),
        lambda: FormOccurrence(command(0), xobject(), None),
        lambda: FormOccurrence(command(0), xobject(), Matrix.identity(), None),
    ],
    ids=[
        "span none",
        "span tuples",
        "source page",
        "source span",
        "resource page",
        "resource category",
        "resource name none",
        "resource name bytes",
        "resource object",
        "image source",
        "image resource",
        "image matrix",
        "image doubt",
        "form source",
        "form resource",
        "form matrix",
        "form doubt",
    ],
)
def test_parts_of_another_type_are_refused(build):
    with pytest.raises(DocumentValueError):
        build()


def test_document_identity_must_be_unique_by_construction():
    with pytest.raises(DocumentValueError):
        PageReference("rapor.pdf", 0)


def test_object_zero_does_not_exist():
    with pytest.raises(DocumentValueError):
        ObjectId(0)

    with pytest.raises(DocumentValueError):
        ObjectId(1, -1)


def test_resource_is_validated():
    with pytest.raises(DocumentValueError):
        xobject("Im0")

    with pytest.raises(DocumentValueError):
        xobject("/Im0", -1)


def test_same_image_drawn_twice_is_two_occurrences():
    first = ImageOccurrence(command(3), xobject(), Matrix.scaling(10, 10))
    second = ImageOccurrence(command(8), xobject(), Matrix.scaling(10, 10))

    assert first != second
    assert first.resource.may_share_object(second.resource)
    assert len({first.source, second.source}) == 2


def test_same_image_on_two_pages_shares_only_the_object():
    other_page = PageReference(PAGE.document_id, 1)

    assert command(3) != command(3, page=other_page)
    # Adlar farklı olsa da aynı nesnedir.
    assert xobject("/Im0").may_share_object(
        xobject("/Resim", page=other_page)
    )


def test_object_numbers_of_different_documents_are_unrelated():
    other_document = PageReference(uuid4(), 0)

    assert not xobject().may_share_object(xobject(page=other_document))


def test_generation_is_part_of_the_object_number():
    assert not xobject().may_share_object(xobject(object_id=ObjectId(7, 1)))


def test_sharing_is_assumed_when_it_cannot_be_ruled_out():
    """Numarasız kaynağın sözlüğü iki sayfada ortak olabilir."""
    other_page = PageReference(PAGE.document_id, 1)
    direct = xobject(object_id=None)

    assert direct.may_share_object(xobject(page=other_page, object_id=None))
    assert not direct.may_share_object(xobject())


def test_same_name_is_a_different_resource_inside_a_form():
    page_image = xobject("/Im0")
    form_image = xobject("/Im0", 4, object_id=ObjectId(9))

    assert page_image != form_image
    assert not page_image.may_share_object(form_image)


def test_nested_uses_of_one_form_have_distinct_contents():
    """Sayfa A formunu iki kez, A da B formunu bir kez çizer."""
    form_a, form_b = xobject("/A"), ObjectId(8)
    contents = []

    for instruction in (2, 5):
        outer = FormOccurrence(
            command(instruction), form_a, Matrix.identity()
        )
        inner = FormOccurrence(
            command(1, *outer.content_path),
            xobject("/B", *outer.content_path, object_id=form_b),
            Matrix.identity(),
        )
        contents.append(command(0, *inner.content_path))

    assert [item.form_path for item in contents] == [(2, 1), (5, 1)]
    assert contents[0].span == contents[1].span
    assert contents[0] != contents[1]


def test_form_may_use_the_resources_of_the_page():
    ImageOccurrence(command(0, 4), xobject("/Im0"), Matrix.identity())


@pytest.mark.parametrize(
    "resource",
    [
        xobject("/Im0", 4),
        xobject(page=PageReference(PAGE.document_id, 1)),
        ResourceReference(PAGE, (), ResourceCategory.FONT, "/Im0", None),
    ],
    ids=["inside a form", "another page", "font"],
)
def test_occurrence_cannot_use_an_unreachable_resource(resource):
    with pytest.raises(DocumentValueError):
        ImageOccurrence(command(0), resource, Matrix.identity())

    with pytest.raises(DocumentValueError):
        FormOccurrence(command(0), resource, Matrix.identity())


def test_inline_image_has_no_resource():
    image = ImageOccurrence(command(0), None, Matrix(0, 30, -20, 0, 100, 5))

    assert image.quad.bottom_left == Point(100, 5)
    assert image.quad.bottom_right == Point(100, 35)
    assert image.quad.top_left == Point(80, 5)


def test_references_are_immutable_and_usable_as_keys():
    source = command(3)

    with pytest.raises(FrozenInstanceError):
        source.instruction = 4

    assert {source: "a"}[command(3)] == "a"
