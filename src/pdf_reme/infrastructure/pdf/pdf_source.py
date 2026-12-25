"""Sıkıştırılacak kaynak PDF'in denetimi ve açılması."""

import errno
from pathlib import Path

import pikepdf

from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
    SourceRejectedError,
)
from pdf_reme.infrastructure.pdf.pdf_decode_limits import (
    exceeds_decode_limits,
)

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
# qpdf hasarlı dosyayı onarırken okuyamadığı sayfaları sessizce atar.
_REPAIR_WARNING = "reconstruct cross-reference"


def check_source_file(source: Path) -> None:
    if not source.exists():
        raise FileNotFoundError(f"PDF bulunamadı: {source}")

    if not source.is_file():
        raise ValueError("Kaynak bir dosya olmalıdır.")

    if source.suffix.lower() != ".pdf":
        raise ValueError("Kaynak dosya PDF olmalıdır.")


def source_fingerprint(source: Path) -> tuple[int, int]:
    status = source.stat()

    return status.st_size, status.st_mtime_ns


def ensure_source_unchanged(
    source: Path,
    fingerprint: tuple[int, int],
) -> None:
    try:
        unchanged = source_fingerprint(source) == fingerprint
    except FileNotFoundError:
        unchanged = False

    if not unchanged:
        raise CompressionError(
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
        pdf = pikepdf.open(source)
    except pikepdf.PasswordError as error:
        raise source_rejected(
            CompressionErrorReason.SOURCE_ENCRYPTED
        ) from error
    except pikepdf.PdfError as error:
        raise source_rejected(
            CompressionErrorReason.SOURCE_CORRUPT
        ) from error
    except OSError as error:
        # Yalnızca başlıktan oluşan kırpık dosyada qpdf EINVAL verir.
        if error.errno != errno.EINVAL:
            raise

        raise source_rejected(
            CompressionErrorReason.SOURCE_CORRUPT
        ) from error

    try:
        reason = _rejection_reason(pdf)
    # PDF adları UTF-8 olmayabilir (UnicodeDecodeError ⊂ ValueError).
    except (
        pikepdf.PdfError,
        AttributeError,
        TypeError,
        ValueError,
    ) as error:
        pdf.close()
        raise source_rejected(
            CompressionErrorReason.SOURCE_CORRUPT
        ) from error

    if reason is not None:
        pdf.close()
        raise source_rejected(reason)

    return pdf


def _rejection_reason(
    pdf: pikepdf.Pdf,
) -> CompressionErrorReason | None:
    if pdf.is_encrypted:
        return CompressionErrorReason.SOURCE_ENCRYPTED

    if any(_contains_signature(item) for item in pdf.objects):
        return CompressionErrorReason.SOURCE_SIGNED

    # Uyarılar, nesnelerin tamamı okunduktan sonra eksiksizdir.
    if not len(pdf.pages) or any(
        _REPAIR_WARNING in str(warning)
        for warning in pdf.get_warnings()
    ):
        return CompressionErrorReason.SOURCE_CORRUPT

    if exceeds_decode_limits(pdf):
        return CompressionErrorReason.SOURCE_TOO_LARGE

    return None


def _contains_signature(value) -> bool:
    """Nesnede veya içine gömülü (dolaylı olmayan)
    sözlüklerde imza sözlüğü arar."""
    # Özyineleme, derin iç içe nesnelerde sınırı aşar.
    pending = [value]

    while pending:
        value = pending.pop()

        if isinstance(value, pikepdf.Array):
            children = value
        elif isinstance(
            value,
            (pikepdf.Dictionary, pikepdf.Stream),
        ):
            if "/ByteRange" in value and "/Contents" in value:
                return True

            children = value.values()
        else:
            continue

        pending.extend(
            child
            for child in children
            if isinstance(child, pikepdf.Object)
            and not child.is_indirect
        )

    return False
