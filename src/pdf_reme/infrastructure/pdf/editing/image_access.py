"""Seçilen görselin bilgileri, kopyası ve dışarı aktarılması."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from math import dist
from pathlib import Path

from pikepdf import Object, Stream
from PIL import Image

from pdf_reme.application.editing.editability import image_decision
from pdf_reme.application.editing.images import (
    MIN_IMAGE_SIDE,
    UNIT_SQUARE,
    ExportLoss,
    ExportMode,
    ImageAction,
    ImageChange,
    ImageDescription,
    ImageFormat,
    ImagePlacement,
    NewImage,
)
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Matrix
from pdf_reme.domain.document.occurrences import ImageOccurrence
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.source import (
    ResourceCategory,
    StaleReferenceError,
)
from pdf_reme.domain.document.text import Color
from pdf_reme.domain.document.values import DocumentValueError
from pdf_reme.infrastructure.pdf.editing.image_edit_check import (
    ExpectedImage,
)
from pdf_reme.infrastructure.pdf.editing.image_pixels import (
    JPEG_2000_SUFFIX,
    JPEG_SUFFIXES,
    WRITTEN_FORMATS,
    DocumentImage,
    as_visible,
    encode,
)
from pdf_reme.infrastructure.pdf.editing.image_writer import (
    image_target,
    page_images,
)
from pdf_reme.infrastructure.pdf.editing.scope_writer import dictionary
from pdf_reme.infrastructure.pdf.editing.surrounding_clips import is_cut
from pdf_reme.infrastructure.pdf.editing.working_document import (
    WorkingDocument,
)

Reason = EditabilityReason
Reasons = frozenset[Reason]
CancelCheck = Callable[[], None]

_ORIGINAL_SUFFIXES = {
    ImageFormat.JPEG: JPEG_SUFFIXES,
    ImageFormat.JPEG_2000: frozenset({JPEG_2000_SUFFIX}),
}
# Silmek ve kaydetmek, görselin yerinin anlaşılmasını gerektirmez.
_PLACED = frozenset(ImageAction) - {ImageAction.DELETE, ImageAction.EXPORT}
_MASKED = frozenset(
    {
        ImageAction.TRANSFORM,
        ImageAction.CROP,
        ImageAction.REPLACE,
        ImageAction.DUPLICATE,
    }
)
_COPIED = frozenset({ImageAction.DUPLICATE})
_FRAMED = frozenset({ImageAction.CROP, ImageAction.DUPLICATE})
_DECODED = frozenset(
    {ImageAction.CROP, ImageAction.DUPLICATE, ImageAction.EXPORT}
)

# Dosyaya taşınamayan görünüm: görselle taşınmayan kırpma alanı ve sayfadaki maske.
_UNREPRODUCED = frozenset({Reason.COMPLEX_CLIP, Reason.SOFT_MASK_STATE})


@dataclass(frozen=True, slots=True, eq=False, weakref_slot=True)
class CopiedImage:
    """`NewImage.payload`: belgedeki bir görselin kopyası."""

    owner: WorkingDocument
    stream: Stream
    # Şablon görselin boyandığı renk.
    color: Color | None


def selected_image(
    document: WorkingDocument, content: PageContent, index: int
) -> ImageOccurrence:
    """İçerik güncel değilse StaleReferenceError."""
    content.page.ensure_current(document.page_reference(content.page.index))

    if not 0 <= index < len(content.images):
        raise StaleReferenceError("Görsel sayfanın güncel içeriğine ait değil.")

    return content.images[index]


def image_refusals(
    document: WorkingDocument,
    content: PageContent,
    image: ImageOccurrence,
    check_cancelled: CancelCheck,
) -> Mapping[ImageAction, Reasons]:
    """Yapılamayan işlemler. Görsel verisinin okunabilirliği ayrıdır."""
    blocking = image_decision(content, image).reasons
    found = {action: set(blocking) for action in ImageAction}

    def refuse(actions: frozenset[ImageAction], reason: Reason) -> None:
        for action in actions:
            found[action].add(reason)

    if image.has_soft_mask_state:
        refuse(_MASKED, Reason.SOFT_MASK_STATE)

    if image.is_blended:
        refuse(_COPIED, Reason.BLENDED_IMAGE)

    if not blocking:
        crop = None

        try:
            crop = image_target(
                document, content, image.source, image.matrix, check_cancelled
            ).block.crop()
            image.matrix.inverse()
        except DocumentValueError:
            crop = None

        if crop is None:
            refuse(_PLACED, Reason.INVALID_GEOMETRY)
        elif crop[1]:
            refuse(_FRAMED, Reason.COMPLEX_CLIP)
        elif is_cut(
            document,
            content,
            image,
            ImagePlacement(image.matrix, crop[0]).outline,
            check_cancelled,
        ):
            refuse(_COPIED, Reason.COMPLEX_CLIP)

    return {
        action: frozenset(reasons)
        for action, reasons in found.items()
        if reasons
    }


def ensure_allowed(
    document: WorkingDocument,
    content: PageContent,
    image: ImageOccurrence,
    action: ImageAction,
    check_cancelled: CancelCheck,
) -> None:
    reasons = image_refusals(document, content, image, check_cancelled).get(
        action
    )

    if reasons:
        raise EditRefusedError(*reasons)


def ensure_change_allowed(
    document: WorkingDocument,
    content: PageContent,
    index: int,
    change: ImageChange | None,
    check_cancelled: CancelCheck,
) -> None:
    image = selected_image(document, content, index)
    actions = set()

    if change is None:
        actions.add(ImageAction.DELETE)
    else:
        ensure_visible_size(change.placement)
        old = page_images(document, content, check_cancelled)[index].placement

        if change.replacement is not None:
            actions.add(ImageAction.REPLACE)
        else:
            if change.placement.matrix != old.matrix:
                actions.add(ImageAction.TRANSFORM)

            if change.placement.crop != old.crop:
                actions.add(ImageAction.CROP)

        if not actions:
            raise EditRefusedError(EditRefusalReason.NO_CHANGE)

    for action in actions:
        ensure_allowed(document, content, image, action, check_cancelled)


def ensure_visible_size(placement: ImagePlacement) -> None:
    """Gözle seçilemeyecek kadar küçük veya çizgiye inmiş görsel konmaz."""
    low_left, low_right, _, high_left = (
        (point.x, point.y) for point in placement.outline.corners
    )
    matrix = placement.matrix
    area = abs(matrix.a * matrix.d - matrix.b * matrix.c)
    crop = placement.crop

    if crop is not None and not UNIT_SQUARE.contains(crop):
        raise EditRefusedError(Reason.INVALID_GEOMETRY)

    if (
        min(dist(low_left, low_right), dist(low_left, high_left))
        < MIN_IMAGE_SIDE
        or not area
    ):
        raise EditRefusedError(EditRefusalReason.IMAGE_TOO_SMALL)


def stored_image(
    document: WorkingDocument,
    image: NewImage | None,
    placement: ImagePlacement,
) -> ExpectedImage:
    """Görselin belgedeki verisi ve o verinin birim karesine göre yeri.
    `image` yoksa belgedeki görsel kullanılmaya devam eder."""
    if image is None:
        return ExpectedImage(placement)

    payload = image.payload

    if isinstance(payload, CopiedImage):
        if payload.owner.is_closed:
            raise EditRefusedError(EditRefusalReason.IMAGE_UNREADABLE)

        data = document.copied_image(payload.owner, payload.stream)
        color = payload.color
    else:
        data, color = document.new_image(payload), None

    crop = placement.crop

    return ExpectedImage(
        ImagePlacement(
            image.orientation @ placement.matrix,
            crop and crop.transformed(image.orientation.inverse()).bounds,
        ),
        data,
        color,
    )


def describe_image(
    document: WorkingDocument,
    content: PageContent,
    index: int,
    check_cancelled: CancelCheck,
) -> ImageDescription:
    occurrence = selected_image(document, content, index)
    refusals = dict(
        image_refusals(document, content, occurrence, check_cancelled)
    )
    image = DocumentImage.read(document, content, occurrence)

    try:
        picture = image.picture(check_cancelled)
    except EditRefusedError as refusal:
        picture = None

        for action in _DECODED:
            refusals[action] = refusals.get(action, frozenset()) | (
                refusal.reasons
            )

    return ImageDescription(
        image.width,
        image.height,
        image.format,
        image.has_transparency,
        _is_shared(document, content, occurrence),
        refusals,
        picture,
    )


def copy_image(
    document: WorkingDocument,
    content: PageContent,
    index: int,
    check_cancelled: CancelCheck,
) -> NewImage:
    occurrence = selected_image(document, content, index)
    ensure_allowed(
        document, content, occurrence, ImageAction.DUPLICATE, check_cancelled
    )
    image = DocumentImage.read(document, content, occurrence)

    if image.is_stencil and image.color is None:
        raise EditRefusedError(Reason.UNREADABLE_IMAGE)

    return NewImage(
        image.width,
        image.height,
        image.format,
        image.has_transparency,
        image.picture(check_cancelled),
        Matrix.identity(),
        CopiedImage(
            document, image.stream, image.color if image.is_stencil else None
        ),
        page_images(document, content, check_cancelled)[index].placement,
    )


def write_image(
    document: WorkingDocument,
    content: PageContent,
    index: int,
    mode: ExportMode,
    suffix: str,
    target: Path,
    check_cancelled: CancelCheck,
) -> frozenset[ExportLoss]:
    """`target` yeni bir geçici dosyadır; biçimi `suffix` belirler."""
    if suffix not in WRITTEN_FORMATS:
        raise ValueError(f"Bu uzantıyla görsel yazılamaz: {suffix}")

    image = _exported_image(document, content, index, check_cancelled)

    if mode is ExportMode.ORIGINAL:
        original = image.original_data()

        if original is not None and suffix in _ORIGINAL_SUFFIXES[original[1]]:
            target.write_bytes(original[0])
            return frozenset()

    pixels = image_pixels(document, content, index, mode, check_cancelled)
    check_cancelled()
    encode(pixels, suffix, target)

    return image.losses


def image_pixels(
    document: WorkingDocument,
    content: PageContent,
    index: int,
    mode: ExportMode,
    check_cancelled: CancelCheck,
    *,
    can_shrink: bool = False,
) -> Image.Image:
    """RGBA. `can_shrink` tam boyutta açılamayacak kadar büyük görseli
    küçültür; yoksa görsel reddedilir."""
    image = _exported_image(document, content, index, check_cancelled)
    size = image.largest_size if can_shrink else (image.width, image.height)
    pixels = image.pixels(size, check_cancelled)

    if mode is ExportMode.VISIBLE:
        reasons = image_refusals(
            document,
            content,
            selected_image(document, content, index),
            check_cancelled,
        ).get(ImageAction.DUPLICATE, frozenset())

        if reasons & _UNREPRODUCED:
            raise EditRefusedError(*(reasons & _UNREPRODUCED))

        placement = page_images(document, content, check_cancelled)[
            index
        ].placement
        pixels = as_visible(
            pixels,
            ImagePlacement(
                placement.matrix @ _displayed(content), placement.crop
            ),
        )

    return pixels


def _exported_image(
    document: WorkingDocument,
    content: PageContent,
    index: int,
    check_cancelled: CancelCheck,
) -> DocumentImage:
    occurrence = selected_image(document, content, index)
    ensure_allowed(
        document, content, occurrence, ImageAction.EXPORT, check_cancelled
    )
    image = DocumentImage.read(document, content, occurrence)

    if image.is_stencil and image.color is None:
        raise EditRefusedError(Reason.UNREADABLE_IMAGE)

    return image


def _displayed(content: PageContent) -> Matrix:
    """Sayfanın dönüşü uygulanmış, y'si yukarı bakan uzaya."""
    width, height = content.geometry.display_size

    return content.geometry.to_image(width, height) @ Matrix(
        1, 0, 0, -1, 0, height
    )


def _is_shared(
    document: WorkingDocument, content: PageContent, image: ImageOccurrence
) -> bool:
    if image.resource is None:
        return False

    drawn = document.resource(image.resource).objgen
    uses = sum(
        other.resource is not None
        and document.resource(other.resource).objgen == drawn
        for other in content.images
    )

    if uses > 1:
        return True

    # Formdaki görsel, form başka yerde de çizildiği için paylaşılabilir.
    forms = {form.content_path: form for form in content.forms}
    path = image.source.form_path
    shared = {drawn} | {
        document.resource(forms[path[:depth]].resource).objgen
        for depth in range(1, len(path) + 1)
    }

    return any(
        not shared.isdisjoint(_drawable(page))
        for number, page in document.page_entries()
        if number != content.page.index
    )


def _drawable(page: Object) -> set[tuple[int, int]]:
    objects = dictionary(
        dictionary(page.get("/Resources")).get(ResourceCategory.XOBJECT.value)
    )

    return {
        item.objgen for item in objects.values() if isinstance(item, Stream)
    }
