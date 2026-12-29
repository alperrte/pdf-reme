"""PDF dosyasının denetlenerek açılması; bütün özelliklerin ortak tabanı.

Buradaki kod neyin yanlış olduğunu saptar. Hangi durumun engel sayılacağına
ve kullanıcıya ne söyleneceğine çağıran özellik karar verir."""

import errno
from pathlib import Path

import pikepdf

from pdf_reme.domain.document.refusal import (
    DocumentRefusalReason,
    DocumentRefusedError,
)
from pdf_reme.infrastructure.pdf.pdf_decode_limits import (
    exceeds_decode_limits,
)
from pdf_reme.infrastructure.pdf.pdf_signatures import contains_signature

# qpdf hasarlı dosyayı onarırken okuyamadığı sayfaları sessizce atar.
REPAIR_WARNING = "reconstruct cross-reference"

# qpdf hasarlı sayfa ağacında PdfError yerine bunu da verir.
_QPDF_ERRORS = (pikepdf.PdfError, pikepdf.QpdfRuntimeError)
# qpdf yalnızca başlıktan oluşan dosyada EINVAL verir; pypdf'in ve
# çözücülerin kendi OSError'larının numarası yoktur.
_DAMAGE_ERRNOS = (None, errno.EINVAL)

# Dosyanın boyutu ve değişiklik zamanı.
FileFingerprint = tuple[int, int]


def check_source_file(source: Path) -> None:
    if not source.exists():
        raise FileNotFoundError(f"PDF bulunamadı: {source}")

    if not source.is_file():
        raise ValueError("Kaynak bir dosya olmalıdır.")

    if source.suffix.lower() != ".pdf":
        raise ValueError("Kaynak dosya PDF olmalıdır.")


def source_fingerprint(source: Path) -> FileFingerprint:
    status = source.stat()

    return status.st_size, status.st_mtime_ns


def is_source_unchanged(source: Path, fingerprint: FileFingerprint) -> bool:
    """Ucuz denetim; içeriğin aynı kaldığını yalnızca dosyanın özeti
    kanıtlar."""
    try:
        return source_fingerprint(source) == fingerprint
    except FileNotFoundError:
        return False


def is_read_failure(error: Exception) -> bool:
    """Disk, izin, bağlantı veya bellek sorunu; belge sağlam olabilir."""
    return isinstance(error, MemoryError) or (
        isinstance(error, OSError) and error.errno not in _DAMAGE_ERRNOS
    )


def open_document(
    source: Path,
    *,
    allow_encrypted: bool,
    allow_signed: bool,
) -> pikepdf.Pdf:
    """Hasarlı veya aşırı büyük açılan belge her zaman, şifreli ve imzalı
    belge izin verilmediyse DocumentRefusedError ile reddedilir. Parola
    istemeden açılmayan belge izinle de açılmaz.

    Dönen belgeyi çağıran kapatır; hata durumunda dosya kapalıdır."""
    try:
        pdf = pikepdf.open(source)
    except pikepdf.PasswordError as error:
        raise DocumentRefusedError(DocumentRefusalReason.ENCRYPTED) from error
    except (*_QPDF_ERRORS, OSError) as error:
        if is_read_failure(error):
            raise

        raise DocumentRefusedError(DocumentRefusalReason.CORRUPT) from error

    try:
        _refuse_unsupported(pdf, allow_encrypted, allow_signed)
    # PDF adları UTF-8 olmayabilir (UnicodeDecodeError ⊂ ValueError).
    except (
        *_QPDF_ERRORS,
        AttributeError,
        TypeError,
        ValueError,
    ) as error:
        pdf.close()
        raise DocumentRefusedError(DocumentRefusalReason.CORRUPT) from error
    except BaseException:
        pdf.close()
        raise

    return pdf


def _refuse_unsupported(
    pdf: pikepdf.Pdf, allow_encrypted: bool, allow_signed: bool
) -> None:
    if pdf.is_encrypted and not allow_encrypted:
        raise DocumentRefusedError(DocumentRefusalReason.ENCRYPTED)

    # Uyarılar bütün nesneler okununca eksiksizdir; bunu imza taraması
    # yapar, bu yüzden imzaya izin verilse de atlanmaz.
    if contains_signature(pdf) and not allow_signed:
        raise DocumentRefusedError(DocumentRefusalReason.SIGNED)

    if not len(pdf.pages) or any(
        REPAIR_WARNING in str(warning) for warning in pdf.get_warnings()
    ):
        raise DocumentRefusedError(DocumentRefusalReason.CORRUPT)

    if exceeds_decode_limits(pdf):
        raise DocumentRefusedError(DocumentRefusalReason.TOO_LARGE)
