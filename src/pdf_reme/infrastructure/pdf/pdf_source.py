"""V1 araçlarının kaynak denetimi: ortak açma mekanizmasının ret nedenlerini
sıkıştırma hatalarına ve kullanıcı mesajlarına çevirir."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pikepdf

from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
    SourceRejectedError,
)
from pdf_reme.domain.document.refusal import (
    DocumentRefusalReason,
    DocumentRefusedError,
)
from pdf_reme.infrastructure.filesystem.file_hash import calculate_sha256
from pdf_reme.infrastructure.pdf.document_source import (
    REPAIR_WARNING,
    FileFingerprint,
    check_source_file,
    is_source_unchanged,
    open_document,
    source_fingerprint,
)
from pdf_reme.infrastructure.pdf.pypdf_errors import PDF_READ_ERRORS

__all__ = [
    "REPAIR_WARNING",
    "check_source_file",
    "ensure_same_content",
    "ensure_source_unchanged",
    "open_compressible_source",
    "rejecting_unreadable",
    "source_fingerprint",
    "source_rejected",
]

_MESSAGES = {
    CompressionErrorReason.SOURCE_ENCRYPTED: (
        "Şifreli PDF sıkıştırılamaz."
    ),
    CompressionErrorReason.SOURCE_SIGNED: (
        "Dijital imzalı PDF sıkıştırılamaz; "
        "değişiklik imzayı geçersiz kılar."
    ),
    CompressionErrorReason.SOURCE_CORRUPT: (
        "PDF dosyası hasarlı veya açılamıyor."
    ),
    CompressionErrorReason.SOURCE_TOO_LARGE: (
        "PDF içindeki veri açıldığında güvenli sınırı aşıyor; "
        "sıkıştırılmadı."
    ),
}
_REASONS = {
    DocumentRefusalReason.ENCRYPTED: CompressionErrorReason.SOURCE_ENCRYPTED,
    DocumentRefusalReason.SIGNED: CompressionErrorReason.SOURCE_SIGNED,
    DocumentRefusalReason.CORRUPT: CompressionErrorReason.SOURCE_CORRUPT,
    DocumentRefusalReason.TOO_LARGE: CompressionErrorReason.SOURCE_TOO_LARGE,
}


def ensure_source_unchanged(
    source: Path,
    fingerprint: FileFingerprint,
) -> None:
    if not is_source_unchanged(source, fingerprint):
        raise _source_changed()


def ensure_same_content(source: Path, sha256: str) -> None:
    try:
        unchanged = calculate_sha256(source) == sha256
    except FileNotFoundError:
        unchanged = False

    if not unchanged:
        raise _source_changed()


@contextmanager
def rejecting_unreadable() -> Iterator[None]:
    """pypdf'in hasarlı yapıda verdiği hatalar tek ret nedenine çevrilir."""
    try:
        yield
    except SourceRejectedError:
        raise
    except PDF_READ_ERRORS as error:
        raise source_rejected(
            CompressionErrorReason.SOURCE_CORRUPT
        ) from error


def _source_changed() -> CompressionError:
    return CompressionError(
        CompressionErrorReason.SOURCE_CHANGED,
        "Kaynak PDF işlem sırasında değişti. Yeniden deneyin.",
    )


def source_rejected(
    reason: CompressionErrorReason,
) -> SourceRejectedError:
    return SourceRejectedError(reason, _MESSAGES[reason])


def open_compressible_source(source: Path) -> pikepdf.Pdf:
    """Şifreli, imzalı, hasarlı veya aşırı büyük açılan kaynağı
    SourceRejectedError ile reddeder; aksi halde açık belgeyi döner."""
    try:
        return open_document(
            source, allow_encrypted=False, allow_signed=False
        )
    except DocumentRefusedError as refusal:
        raise source_rejected(
            _REASONS[refusal.reason]
        ) from refusal.__cause__
