"""Motorun nedenlerinin kullanıcıya gösterilen metni."""

from pdf_reme.application.compression.cancellation import (
    CompressionCancelled,
)
from pdf_reme.application.editing.pages import PageEditError
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
    RefusalReason,
)
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.refusal import DocumentRefusedError
from pdf_reme.domain.document.source import StaleReferenceError
from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.editor.controls import tr

# Aynı şeyi yapması istenen nedenler tek metni paylaşır.
_UNVERIFIED = "edit.refusal.unverified"


def _image_key(reason: RefusalReason) -> str:
    return f"edit.image.refusal.{reason.value}"


_REFUSALS = {
    EditRefusalReason.WORDS_MERGED: "edit.refusal.text_overlap",
    EditRefusalReason.WORD_SPLIT: "edit.refusal.text_overlap",
    EditRefusalReason.HIDDEN_RESULT: _UNVERIFIED,
    EditRefusalReason.OLD_TEXT_TRACE: _UNVERIFIED,
    EditRefusalReason.TOO_SMALL_TO_VERIFY: _UNVERIFIED,
    EditRefusalReason.TEXT_MISMATCH: _UNVERIFIED,
    EditRefusalReason.UNSELECTED_TEXT_CHANGED: _UNVERIFIED,
    EditRefusalReason.UNSELECTED_CONTENT_CHANGED: _UNVERIFIED,
    EditRefusalReason.DOCUMENT_CHANGED: _UNVERIFIED,
    EditRefusalReason.INVALID_OUTPUT: _UNVERIFIED,
    EditRefusalReason.FONT_NOT_EMBEDDABLE: (
        "edit.refusal.unsupported_character"
    ),
    EditabilityReason.INVALID_GEOMETRY: "edit.refusal.damaged_content",
    EditabilityReason.CONFLICTING_UNICODE: "edit.refusal.unknown_character",
    EditabilityReason.EMPTY_SELECTION: "edit.refusal.ambiguous_selection",
    EditRefusalReason.IMAGE_MISMATCH: _UNVERIFIED,
    **{
        reason: _image_key(reason)
        for reason in (
            EditRefusalReason.IMAGE_TOO_LARGE,
            EditRefusalReason.IMAGE_UNREADABLE,
            EditRefusalReason.IMAGE_TOO_SMALL,
            EditRefusalReason.COVERS_TEXT,
            EditRefusalReason.COVERS_IMAGE,
            EditRefusalReason.PARTLY_HIDDEN,
            EditabilityReason.SOFT_MASK_STATE,
            EditabilityReason.BLENDED_IMAGE,
            EditabilityReason.COMPLEX_CLIP,
            EditabilityReason.UNREADABLE_IMAGE,
        )
    },
}
# Birden çok neden varsa kullanıcının giderebileceği önce söylenir.
_FIRST = (
    EditRefusalReason.OUTSIDE_VISIBLE_AREA,
    EditRefusalReason.TEXT_OVERLAP,
    EditRefusalReason.WORDS_MERGED,
    EditRefusalReason.WORD_SPLIT,
    EditRefusalReason.DRAWING_OVERLAP,
    EditRefusalReason.UNDER_ANNOTATION,
    EditRefusalReason.UNSUPPORTED_CHARACTER,
    EditabilityReason.SEVERAL_FORMS,
    EditabilityReason.SCATTERED_SELECTION,
    EditabilityReason.AMBIGUOUS_SELECTION,
)
# Görselde ayrı anlatılan nedenler, kullanıcının giderebileceği önde.
# Burada olmayan, doğrulanamamış sayılır.
_IMAGE_REASONS = (
    EditRefusalReason.IMAGE_TOO_LARGE,
    EditRefusalReason.IMAGE_UNREADABLE,
    EditRefusalReason.IMAGE_TOO_SMALL,
    EditRefusalReason.OUTSIDE_VISIBLE_AREA,
    EditRefusalReason.COVERS_TEXT,
    EditRefusalReason.COVERS_IMAGE,
    EditRefusalReason.PARTLY_HIDDEN,
    EditRefusalReason.UNDER_ANNOTATION,
    EditRefusalReason.NO_CHANGE,
    EditabilityReason.HIDDEN_LAYER,
    EditabilityReason.SOFT_MASK_STATE,
    EditabilityReason.BLENDED_IMAGE,
    EditabilityReason.COMPLEX_CLIP,
    EditabilityReason.UNREADABLE_IMAGE,
    EditabilityReason.UNSUPPORTED_STRUCTURE,
    EditabilityReason.DAMAGED_CONTENT,
    EditabilityReason.INVALID_GEOMETRY,
)


def refusal_key(reasons: frozenset[RefusalReason]) -> str:
    reason = min(
        reasons,
        key=lambda one: (
            _FIRST.index(one) if one in _FIRST else len(_FIRST),
            one.value,
        ),
    )

    return _REFUSALS.get(reason, f"edit.refusal.{reason.value}")


def image_refusal_key(reasons: frozenset[RefusalReason]) -> str:
    if EditRefusalReason.SESSION_FULL in reasons:
        return refusal_key(frozenset((EditRefusalReason.SESSION_FULL,)))

    reason = next((one for one in _IMAGE_REASONS if one in reasons), None)

    return _image_key(reason) if reason else "edit.image.refusal.unverified"


def explain_image(error: Exception) -> str:
    """`explain`, metinden değil görselden söz ederek."""
    if isinstance(error, EditRefusedError):
        return tr(image_refusal_key(error.reasons))

    if isinstance(error, StaleReferenceError):
        return tr("edit.image.stale")

    return explain(error)


def explain(error: Exception) -> str:
    """Hatanın, ne yapılabileceğini de söyleyen metni."""
    if isinstance(error, EditRefusedError):
        return tr(refusal_key(error.reasons))

    if isinstance(error, PageEditError):
        return tr(f"edit.page_error.{error.reason.value}")

    if isinstance(error, DocumentRefusedError):
        return tr(f"edit.document.{error.reason.value}")

    if isinstance(error, StaleReferenceError):
        return tr("edit.message.stale")

    if isinstance(error, CompressionCancelled):
        return tr("op.error.cancelled")

    if isinstance(error, FileExistsError):
        return tr("edit.save.name_taken")

    return tr(f"op.error.{backend_gateway.error_reason(error)}")
