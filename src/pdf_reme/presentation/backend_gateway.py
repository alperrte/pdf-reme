import json
import logging
import math
import shutil
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pikepdf
from PIL import Image, ImageOps
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from sqlalchemy.exc import SQLAlchemyError

from pdf_reme.application.bates.errors import (
    BatesError,
    BatesErrorReason,
)
from pdf_reme.application.bates.options import BatesOptions, BatesStyle
from pdf_reme.application.bates.overlap import OverlapReport
from pdf_reme.application.bates.plan import DocumentNumbers
from pdf_reme.application.bates.preview import (
    BatesPreviewRequest,
    BatesPreviewResult,
)
from pdf_reme.application.bates.progress import BatesStage
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.application.compression.options import (
    ColorMode,
    PdfCompressionOptions,
)
from pdf_reme.application.compression.progress import (
    CompressionStage,
)
from pdf_reme.application.compression.result import (
    CompressionForecast,
)
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.application.enhancement.errors import (
    EnhancementError,
    EnhancementErrorReason,
)
from pdf_reme.application.enhancement.options import (
    ScanEnhancementOptions,
)
from pdf_reme.application.enhancement.progress import (
    EnhancementStage,
)
from pdf_reme.application.enhancement.result import (
    PagePreview,
)
from pdf_reme.application.pdf_analysis import PdfAnalysisResult
from pdf_reme.application.services.encryption_cleanup import (
    CleanupRefusedError,
    EncryptionCleanup,
)
from pdf_reme.application.services.generated_documents import (
    GeneratedDocuments,
    adding_documents,
)
from pdf_reme.application.services.import_document_service import (
    ImportDocumentService,
)
from pdf_reme.application.services.library_service import LibraryService
from pdf_reme.application.services.page_selection_parser import (
    PageSelectionParser,
)
from pdf_reme.application.services.trash_service import TrashService
from pdf_reme.application.use_cases.compress_pdf import (
    CompressPdfResult,
    CompressPdfUseCase,
)
from pdf_reme.application.use_cases.convert_images_to_pdf import (
    ConvertImagesToPdfUseCase,
)
from pdf_reme.application.use_cases.convert_office_to_pdf import (
    ConvertOfficeToPdfUseCase,
)
from pdf_reme.application.use_cases.convert_pdf_to_images import (
    ConvertPdfToImagesUseCase,
)
from pdf_reme.application.use_cases.decrypt_pdf import DecryptPdfUseCase
from pdf_reme.application.use_cases.encrypt_pdf import (
    EncryptedCopy,
    EncryptPdfUseCase,
)
from pdf_reme.application.use_cases.enhance_pdf import (
    EnhancePdfResult,
    EnhancePdfUseCase,
)
from pdf_reme.application.use_cases.merge_pdfs import MergePdfsUseCase
from pdf_reme.application.use_cases.number_pdfs import (
    BatesSource,
    NumberedPdf,
    NumberPdfsUseCase,
)
from pdf_reme.application.use_cases.split_pdf import SplitPdfUseCase
from pdf_reme.domain.repositories.document_repository import DocumentRepository
from pdf_reme.infrastructure.conversion.image_to_pdf_service import (
    ImageToPdfService,
)
from pdf_reme.infrastructure.conversion.office_to_pdf_service import (
    OfficeToPdfService,
)
from pdf_reme.infrastructure.conversion.pdf_to_image_service import (
    PdfToImageService,
)
from pdf_reme.infrastructure.database.init_db import init_database
from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.infrastructure.database.repositories.document_repository import (
    SQLAlchemyDocumentRepository,
)
from pdf_reme.infrastructure.database.session import session_scope
from pdf_reme.infrastructure.filesystem.file_hash import calculate_sha256
from pdf_reme.infrastructure.filesystem.file_names import (
    checked_file_name,
    unique_path,
)
from pdf_reme.infrastructure.filesystem.file_validation import (
    SUPPORTED_EXTENSIONS,
)
from pdf_reme.infrastructure.filesystem.trash_file_manager import (
    TrashFileManager,
    TrashIOError,
)
from pdf_reme.infrastructure.pdf.copy_integrity import IncompleteCopyError
from pdf_reme.infrastructure.pdf.drawable_images import is_drawable
from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher
from pdf_reme.infrastructure.pdf.page_count import read_page_count
from pdf_reme.infrastructure.pdf.pdf_compression_pipeline import (
    PdfCompressionPipeline,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.pdf_merge_service import PdfMergeService
from pdf_reme.infrastructure.pdf.pdf_security_service import (
    PdfSecurityService,
)
from pdf_reme.infrastructure.pdf.pdf_signatures import (
    find_detached_signature,
    has_signed_field,
)
from pdf_reme.infrastructure.pdf.pdf_split_service import PdfSplitService
from pdf_reme.presentation import app_settings
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.runtime_paths import bundled_libreoffice_dir
from pdf_reme.shared.clock import local_now
from pdf_reme.shared.paths.app_paths import AppPaths

logger = logging.getLogger(__name__)


# Presentation katmanının application/infrastructure servislerine
# tek giriş noktası. Her sayfa kendi session_scope()/repository/
# servis kurulum tekrarını yazmasın diye burada toplandı. session_scope()
# çıkışta commit eder; SQLAlchemy'nin varsayılan expire_on_commit=True
# davranışı yüzünden commit sonrası tüm alanlar "expired" olur ve session
# kapandıktan sonra (sayfalar Document alanlarını okurken) DetachedInstanceError
# fırlatır. Bunu infrastructure/session.py'a dokunmadan, sadece bu presentation
# katmanı dosyasında, session bazında expire_on_commit=False ayarlayarak çözüyoruz.
@contextmanager
def _scope():
    with session_scope() as session:
        session.expire_on_commit = False
        yield session


def _adding_documents() -> AbstractContextManager[DocumentRepository]:
    return adding_documents(_scope())


@contextmanager
def _trash() -> Iterator[TrashService]:
    """Kayıt commit edilemezse taşınan dosyalar eski yerine döner."""
    files = TrashFileManager(AppPaths())

    try:
        with _scope() as session:
            yield TrashService(SQLAlchemyDocumentRepository(session), files)
    except Exception:
        files.undo_moves()
        raise


def initialize() -> None:
    """Eksik tabloları oluşturur (ör. temiz kurulum); var olan veriye dokunmaz."""
    init_database()


def _library_service(session) -> LibraryService:
    return LibraryService(
        SQLAlchemyDocumentRepository(session)
    )


def _sort_by_created_at_desc(
    documents: list[Document],
) -> list[Document]:
    # Belgeleri en son eklenen en üstte olacak şekilde sıralar.
    # LibraryService'in filtre metotları
    # kendi çıktısını sıralamıyor; repository.get_all() SQL tarafında
    # created_at DESC ile sıralasa da, eşit created_at değerlerinde
    # (toplu içe aktarımdan gelen belgeler gibi) veritabanı motoru
    # kararlı bir sıra garanti etmez. Bu da örn. bir belge favoriye
    # eklenip liste yenilendiğinde kartın listede yer değiştirmesi
    # gibi kullanıcıyı şaşırtan bir davranışa yol açar. id'yi ikincil
    # anahtar olarak kullanmak, her `refresh()` çağrısında aynı sırayı
    # garanti eder.
    return sorted(
        documents,
        key=lambda document: (document.created_at, document.id),
        reverse=True,
    )


def fetch_library_documents() -> list[Document]:
    with _scope() as session:
        return _sort_by_created_at_desc(
            _library_service(session).get_active_documents()
        )


def find_active_document_by_path(path: str) -> Document | None:
    """`path`'in kütüphanedeki (aktif) karşılığını bulur; yoksa `None`.

    Şifreleme sonrası temizlikte (bkz. `encrypt_pdf`), kaynağın kütüphane
    kopyasını çöpe taşıyabilmek için orijinal dosya yoluna göre eşleşen
    belgeyi bulmak gerekir.
    """
    source = Path(path)

    for document in fetch_library_documents():
        try:
            if _is_same_file(source, Path(document.stored_path)):
                return document
        except OSError:
            continue

    return None


def _is_same_file(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True

    # Ağ yolu aynı dosyayı başka adla gösterebilir. Sabit bağ ise ayrı bir
    # dosya adıdır; biri silinirken öbürüne dokunulmaz.
    return first.samefile(second) and first.stat().st_nlink == 1


# Favori sırası: Document modelinde "favoriye eklenme zamanı" alanı yok
# (application/infrastructure salt-okunur). "En son favorilenen en üstte"
# davranışı için, belge id -> artan sıra numarası eşlemesini uygulama
# veri klasöründeki küçük bir JSON dosyasında tutuyoruz. Kaydı olmayan
# (bu özellikten önce favorilenmiş) belgeler listenin altında, kendi
# aralarında created_at'e göre sıralanır.
def _favorite_order_file():
    return AppPaths().data_dir / "favorite_order.json"


def _load_favorite_order() -> dict[str, int]:
    try:
        raw = json.loads(
            _favorite_order_file().read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return {}

    if not isinstance(raw, dict):
        return {}

    return {
        str(key): value
        for key, value in raw.items()
        if isinstance(value, int)
    }


def _save_favorite_order(order: dict[str, int]) -> None:
    path = _favorite_order_file()

    try:
        temp_path = path.with_suffix(".json.part")
        temp_path.write_text(json.dumps(order), encoding="utf-8")
        temp_path.replace(path)
    except OSError:
        # Sıra bilgisi kozmetik; yazılamazsa favori işlemi başarısız olmasın.
        pass


def _record_favorite_state(
    document_id: str,
    is_favorite: bool,
) -> None:
    order = _load_favorite_order()

    if is_favorite:
        order[document_id] = max(order.values(), default=0) + 1
    else:
        order.pop(document_id, None)

    _save_favorite_order(order)


def fetch_favorites() -> list[Document]:
    with _scope() as session:
        documents = _library_service(session).get_favorites()

    order = _load_favorite_order()

    return sorted(
        documents,
        key=lambda document: (
            order.get(document.id, 0),
            document.created_at,
            document.id,
        ),
        reverse=True,
    )


def fetch_recent(
    limit: int = 50,
) -> list[Document]:
    with _scope() as session:
        return _library_service(session).get_recent_documents(
            limit=limit
        )


def fetch_trashed() -> list[Document]:
    with _trash() as trash:
        return trash.get_trashed_documents()


def toggle_favorite(
    document_id: str,
) -> Document:
    try:
        with _scope() as session:
            document = _library_service(session).toggle_favorite(
                document_id
            )

    except Exception as error:
        raise _operation_error_from(error) from error

    _record_favorite_state(document.id, document.is_favorite)

    return document


def set_favorite(
    document_id: str,
    value: bool,
) -> Document:
    try:
        with _scope() as session:
            service = _library_service(session)
            document = service.repository.get_by_id(document_id)

            if document is None:
                raise OperationError("not_found")

            if document.is_favorite != value:
                document = service.toggle_favorite(document_id)

    except Exception as error:
        raise _operation_error_from(error) from error

    _record_favorite_state(document.id, document.is_favorite)

    return document


def mark_as_opened(
    document_id: str,
) -> Document:
    with _scope() as session:
        return _library_service(session).mark_as_opened(
            document_id
        )


def move_to_trash(
    document_id: str,
) -> Document:
    try:
        with _trash() as trash:
            return trash.move_to_trash(document_id)

    except Exception as error:
        raise _operation_error_from(error) from error


def restore_from_trash(
    document_id: str,
) -> Document:
    try:
        with _trash() as trash:
            return trash.restore(document_id)

    except Exception as error:
        raise _operation_error_from(error) from error


def permanently_delete(
    document_id: str,
) -> None:
    try:
        with _trash() as trash:
            trash.permanently_delete(document_id)

    except Exception as error:
        raise _operation_error_from(error) from error


def clear_trash() -> tuple[int, int]:
    """(silinen, silinemeyip çöpte kalan) belge sayısı."""
    with _trash() as trash:
        return trash.clear_trash(), len(trash.get_trashed_documents())


def delete_expired_trash() -> int:
    """Çöp kutusunda saklama süresi dolan belgeleri kalıcı olarak siler."""
    now = local_now()
    retention = timedelta(days=TrashService.TRASH_RETENTION_DAYS)

    if now - app_settings.trash_retention_start(now) < retention:
        return 0

    with _trash() as trash:
        return trash.cleanup_expired(now)


@dataclass(frozen=True)
class ImportOutcome:
    """Tek bir dosyanın içe aktarma sonucu (sunum katmanı için)."""

    path: str
    status: str  # "imported" | "duplicate" | "failed"
    reason: str | None = None
    existing_name: str | None = None
    existing_trashed: bool = False


# Alt katmanların döndürdüğü hata metinleri -> sunum katmanı neden kodları.
_ERROR_REASONS = {
    "Dosya bulunamadı.": "not_found",
    "Desteklenmeyen dosya türü.": "unsupported",
    "Şifreli PDF.": "encrypted",
}

_CORRUPT_REASONS = {
    "pdf": "corrupt_pdf",
    "image": "corrupt_image",
}


def _failure_reason(path: Path, error: str | None) -> str:
    reason = _ERROR_REASONS.get(error or "")

    if reason is not None:
        return reason

    if error and "bozuk" in error:
        return _CORRUPT_REASONS.get(
            SUPPORTED_EXTENSIONS.get(path.suffix.lower(), ""),
            "corrupt_office",
        )

    return "unknown"


def _precheck_failure(path: Path) -> str | None:
    if not path.is_file():
        return "not_found"

    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        return "unsupported"

    try:
        if path.stat().st_size == 0:
            return "empty"

        with path.open("rb") as handle:
            handle.read(1)

    except PermissionError:
        return "no_access"

    except OSError:
        return "unreadable"

    return None


def _find_existing(path: Path) -> tuple[str | None, bool]:
    try:
        sha256 = calculate_sha256(path)

        with _scope() as session:
            existing = SQLAlchemyDocumentRepository(
                session
            ).get_by_sha256(sha256)

            if existing is None:
                return None, False

            return existing.display_name, existing.status == "trashed"

    # Yalnızca bilgi amaçlı arama; hatası içe aktarmayı düşürmemeli.
    except Exception:  # noqa: BLE001
        return None, False


def import_documents(
    source_paths: list[str],
    *,
    passwords: dict[str, str] | None = None,
) -> list[ImportOutcome]:
    """`passwords`, önceden (örn. bir parola diyaloğuyla) doğrulanmış
    `{kaynak_yol: parola}` eşlemesidir; şifreli PDF'ler için kullanılır ve
    hiçbir yere yazılmaz, yalnızca bu çağrı süresince bellekte tutulur."""

    service = ImportDocumentService(AppPaths())
    outcomes: list[ImportOutcome] = []
    passwords = passwords or {}

    for raw_path in source_paths:
        path = Path(raw_path)

        reason = _precheck_failure(path)

        if reason is not None:
            outcomes.append(ImportOutcome(raw_path, "failed", reason))
            continue

        try:
            result = service.import_document(
                path, password=passwords.get(raw_path)
            )

        # Bir dosyanın hatası kalan dosyaları durdurmamalı.
        except Exception as error:  # noqa: BLE001
            _log_failure("İçe aktarma", "save_failed", error)
            outcomes.append(ImportOutcome(raw_path, "failed", "save_failed"))
            continue

        if result.imported:
            outcomes.append(ImportOutcome(raw_path, "imported"))

        elif result.duplicate_document is not None:
            name, trashed = _find_existing(path)

            outcomes.append(
                ImportOutcome(
                    raw_path,
                    "duplicate",
                    existing_name=name,
                    existing_trashed=trashed,
                )
            )

        else:
            outcomes.append(
                ImportOutcome(
                    raw_path,
                    "failed",
                    _failure_reason(path, result.error),
                )
            )

    return outcomes


# ----------------------------------------------------------------------
# Dönüştürme ve PDF düzenleme
# ----------------------------------------------------------------------


class OperationError(Exception):
    """Dönüştürme/düzenleme hatası; `reason` sunum katmanı neden kodudur."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)

        self.reason = reason


_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
_OFFICE_EXTENSIONS = {".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx"}

CONVERT_SUPPORTED_EXTENSIONS = (
    _IMAGE_EXTENSIONS | _OFFICE_EXTENSIONS | {".pdf"}
)


def detect_convert_kind(paths: list[str]) -> str:
    """Seçilen dosyalardan dönüştürme türünü otomatik algılar.

    "images_to_pdf" | "pdf_to_images" | "office_to_pdf" |
    "mixed" (birden çok türün karışımı) | "unsupported" | "empty".
    """
    if not paths:
        return "empty"

    kinds: set[str] = set()

    for raw_path in paths:
        extension = Path(raw_path).suffix.lower()

        if extension in _IMAGE_EXTENSIONS:
            kinds.add("images_to_pdf")
        elif extension == ".pdf":
            kinds.add("pdf_to_images")
        elif extension in _OFFICE_EXTENSIONS:
            kinds.add("office_to_pdf")
        else:
            return "unsupported"

    if len(kinds) > 1:
        return "mixed"

    return next(iter(kinds))


# Her sıkıştırma hata nedeninin sunum katmanı kodu (`op.error.<kod>`).
_COMPRESSION_ERROR_CODES = {
    CompressionErrorReason.OUTPUT_INVALID: "compression_failed",
    CompressionErrorReason.RASTER_UNAVAILABLE: "raster_unavailable",
    CompressionErrorReason.OUTPUT_LOCKED: "output_locked",
    CompressionErrorReason.DISK_FULL: "disk_full",
    CompressionErrorReason.PERMISSION_DENIED: "permission_denied",
    CompressionErrorReason.HARD_LINK_UNSUPPORTED: "hard_link_unsupported",
    CompressionErrorReason.OUTPUT_WRITE_FAILED: "write_failed",
    CompressionErrorReason.SOURCE_CORRUPT: "corrupt_pdf",
    CompressionErrorReason.SOURCE_ENCRYPTED: "encrypted",
    CompressionErrorReason.SOURCE_SIGNED: "signed",
    CompressionErrorReason.SOURCE_CHANGED: "source_changed",
    CompressionErrorReason.SOURCE_TOO_LARGE: "source_too_large",
}


_ENHANCEMENT_ERROR_CODES = {
    EnhancementErrorReason.NOTHING_TO_ENHANCE: "nothing_to_enhance",
    EnhancementErrorReason.OUTPUT_INVALID: "enhancement_failed",
}


_BATES_ERROR_CODES = {
    BatesErrorReason.NOTHING_TO_NUMBER: "nothing_to_number",
    BatesErrorReason.UNSUPPORTED_CHARACTER: "unsupported_character",
    BatesErrorReason.OUTPUT_INVALID: "bates_failed",
}


def _operation_error_from(error: Exception) -> OperationError:
    if isinstance(error, OperationError):
        return error

    message = str(error)

    if isinstance(error, CompressionCancelled):
        return OperationError("cancelled", message)

    # SourceRejectedError aynı zamanda ValueError'dır: önce nedene bakılır.
    if isinstance(error, CompressionError):
        return OperationError(_COMPRESSION_ERROR_CODES[error.reason], message)

    if isinstance(error, IncompleteCopyError):
        return OperationError("copy_incomplete", message)

    if isinstance(error, CleanupRefusedError):
        return OperationError(error.reason.value, message)

    if isinstance(error, pikepdf.PdfError):
        return OperationError("corrupt_pdf", message)

    if isinstance(error, SQLAlchemyError):
        return OperationError("library_failed", message)

    if isinstance(error, FileExistsError):
        return OperationError("output_exists", message)

    if isinstance(error, PermissionError):
        return OperationError("permission_denied", message)

    # Geçici klasörde dolan disk ham OSError olarak gelir.
    if isinstance(error, OSError) and OutputPublisher.is_disk_full(error):
        return OperationError("disk_full", message)

    if isinstance(error, FileNotFoundError):
        if "LibreOffice" in message:
            return OperationError("libreoffice_missing", message)

        return OperationError("not_found", message)

    if isinstance(error, TimeoutError):
        return OperationError("timeout", message)

    if isinstance(error, ValueError):
        lowered = message.lower()

        if "belge bulunamadı" in lowered:
            return OperationError("not_found", message)

        # Şifreleme mesajları genel "şifreli" kontrolünden önce ayrışır.
        if "zaten şifreli" in lowered:
            return OperationError("already_encrypted", message)

        if "şifreli değil" in lowered:
            return OperationError("not_encrypted", message)

        if "parolası yanlış" in lowered:
            return OperationError("wrong_password", message)

        if "parolası boş" in lowered or "parolası yalnızca" in lowered:
            return OperationError("invalid_password", message)

        if "şifreli" in lowered:
            return OperationError("encrypted", message)

        if "en az iki dosya" in lowered:
            return OperationError("merge_needs_two", message)

        if "parça sayısı" in lowered or "iki parçaya" in lowered:
            return OperationError("invalid_parts", message)

        if (
            "sayfa" in lowered
            and "tüm sayfalar silinemez" not in lowered
            and (
                "geçersiz" in lowered
                or "seçil" in lowered
                or "grup" in lowered
                or "aşıyor" in lowered
            )
        ):
            return OperationError("invalid_range", message)

        if "dosya adı" in lowered or "klasör yolu" in lowered:
            return OperationError("invalid_name", message)

        if "tüm sayfalar silinemez" in lowered:
            return OperationError("all_pages_deleted", message)

        return OperationError("invalid_input", message)

    if isinstance(error, PyPdfError):
        return OperationError("corrupt_pdf", message)

    if isinstance(error, TrashIOError):
        return OperationError("trash_io_failed", message)

    if isinstance(error, RuntimeError):
        return OperationError("conversion_failed", message)

    return OperationError("unknown", message)


def read_pdf_page_count(path: str) -> int:
    """PDF'in sayfa sayısı; şifreli/bozuk/eksik dosyada OperationError."""
    try:
        reader = PdfReader(str(path))

        if reader.is_encrypted:
            raise OperationError("encrypted")

        return read_page_count(Path(path), reader)

    except OperationError:
        raise

    except FileNotFoundError as error:
        raise OperationError("not_found", str(error)) from error

    except Exception as error:
        raise OperationError("corrupt_pdf", str(error)) from error


def parse_page_selection(expression: str, total_pages: int) -> list[int]:
    try:
        return PageSelectionParser().parse(expression, total_pages)

    except ValueError as error:
        raise OperationError("invalid_range", str(error)) from error


@dataclass(frozen=True)
class ConvertRequest:
    """Tek bir dönüştürme işi (sunum katmanının seçimleri)."""

    paths: list[str]
    output_name: str = ""
    page_numbers: list[int] | None = None
    dpi: int = 150
    quality: int = 90
    # Office: True ise tüm dosyalar tek PDF'te birleştirilir.
    combine: bool = False
    # Görsel -> PDF: "a4" (beyaz A4'te ortalı) | "original" (görsel boyutu).
    page_mode: str = "a4"


ProgressReport = Callable[[int, str], None]

# A4 @ 150 DPI
_A4_SHORT_SIDE = 1240
_A4_LONG_SIDE = 1754
_A4_MARGIN_RATIO = 0.05


class _Progress:
    """Yalnızca ileri giden, yinelenmeyen ilerleme bildirimi."""

    def __init__(self, report: ProgressReport | None) -> None:
        self._report = report
        self._last_percent = -1
        self._last_text = ""
        self._lock = threading.Lock()

    def __call__(self, percent: float, text: str = "") -> None:
        if self._report is None:
            return

        percent = int(max(0, min(100, percent)))

        with self._lock:
            percent = max(percent, self._last_percent)

            if percent == self._last_percent and text == self._last_text:
                return

            self._last_percent = percent
            self._last_text = text

            self._report(percent, text)


@contextmanager
def _estimated_progress(
    progress: _Progress,
    start: float,
    end: float,
    text: str,
    expected_seconds: float = 10.0,
):
    """Bloklayan tek bir işin içi için zamana dayalı (tahmini) ilerleme.

    LibreOffice çağrısı bitene kadar ara değer vermediğinden yüzde,
    aralığın %95'ine asimptotik olarak yaklaşır; iş bitince çağıran
    aralığın sonunu bildirir.
    """
    stop = threading.Event()

    def loop() -> None:
        began = time.monotonic()

        while not stop.wait(0.25):
            fraction = 1 - math.exp(
                -(time.monotonic() - began) / expected_seconds
            )

            progress(start + (end - start) * 0.95 * fraction, text)

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()

    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=1)


def _prepare_a4_page(source: str, target: Path) -> None:
    """Görseli beyaz zeminli A4 sayfaya ortalayıp JPEG olarak kaydeder."""
    with Image.open(source) as opened:
        image = ImageOps.exif_transpose(opened)

        if image.mode in {"RGBA", "LA"} or (
            image.mode == "P" and "transparency" in image.info
        ):
            rgba = image.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.getchannel("A"))
            image = flat
        else:
            image = image.convert("RGB")

        landscape = image.width > image.height

        size = (
            (_A4_LONG_SIDE, _A4_SHORT_SIDE)
            if landscape
            else (_A4_SHORT_SIDE, _A4_LONG_SIDE)
        )

        margin = round(min(size) * _A4_MARGIN_RATIO)

        fitted = ImageOps.contain(
            image,
            (size[0] - margin * 2, size[1] - margin * 2),
            Image.Resampling.LANCZOS,
        )

        canvas = Image.new("RGB", size, (255, 255, 255))
        canvas.paste(
            fitted,
            ((size[0] - fitted.width) // 2, (size[1] - fitted.height) // 2),
        )

        canvas.save(target, format="JPEG", quality=92, dpi=(150, 150))


def _new_convert_workspace() -> Path:
    workspace = AppPaths().temp_dir / f"convert_{uuid4().hex[:10]}"
    workspace.mkdir(parents=True, exist_ok=True)

    return workspace


def _convert_images(
    request: ConvertRequest,
    repository: DocumentRepository,
    progress: _Progress,
) -> list[Document]:
    image_paths = list(request.paths)
    total = len(image_paths)

    workspace: Path | None = None

    try:
        if request.page_mode == "a4":
            workspace = _new_convert_workspace()
            prepared: list[str] = []

            for index, source in enumerate(image_paths):
                target = workspace / f"{index:04d}.jpg"

                _prepare_a4_page(source, target)
                prepared.append(str(target))

                progress(
                    (index + 1) / total * 85,
                    f"{index + 1}/{total} — {Path(source).name}",
                )

            image_paths = prepared

        else:
            progress(85, "")

        document = ConvertImagesToPdfUseCase(
            repository, ImageToPdfService(), AppPaths()
        ).execute(image_paths, request.output_name)

        return [document]

    finally:
        if workspace is not None:
            shutil.rmtree(workspace, ignore_errors=True)


def _office_service() -> OfficeToPdfService:
    # Portable pakette `runtime/libreoffice` varsa o kullanılır; yoksa servis
    # kurulu LibreOffice'i (standart konumlar, PATH) arar.
    return OfficeToPdfService(runtime_path=bundled_libreoffice_dir())


def _convert_office(
    request: ConvertRequest,
    repository: DocumentRepository,
    progress: _Progress,
) -> list[Document]:
    paths = AppPaths()
    sources = list(request.paths)
    total = len(sources)

    combine = request.combine and total > 1

    # Birleştirmede son %10 birleştirme adımına ayrılır.
    span = 90 if combine else 100

    def slot(index: int) -> tuple[float, float]:
        return index / total * span, (index + 1) / total * span

    if not combine:
        use_case = ConvertOfficeToPdfUseCase(
            repository, _office_service(), paths
        )

        documents: list[Document] = []

        for index, source in enumerate(sources):
            begin, finish = slot(index)
            label = f"{index + 1}/{total} — {Path(source).name}"

            name = (
                request.output_name
                if total == 1 and request.output_name
                else Path(source).stem
            )

            with _estimated_progress(progress, begin, finish, label):
                documents.append(use_case.execute(source, name))

            progress(finish, label)

        return documents

    workspace = _new_convert_workspace()

    try:
        service = _office_service()
        temp_pdfs: list[Path] = []

        for index, source in enumerate(sources):
            begin, finish = slot(index)
            label = f"{index + 1}/{total} — {Path(source).name}"
            target = workspace / f"{index:04d}.pdf"

            with _estimated_progress(progress, begin, finish, label):
                service.convert(source, target)

            temp_pdfs.append(target)
            progress(finish, label)

        name = request.output_name or f"{Path(sources[0]).stem}_merged"

        document = MergePdfsUseCase(
            repository, PdfMergeService(), paths
        ).execute(temp_pdfs, name)

        return [document]

    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def _convert_pdf_to_images(
    request: ConvertRequest,
    repository: DocumentRepository,
    progress: _Progress,
) -> list[Document]:
    paths = AppPaths()
    sources = list(request.paths)
    single = len(sources) == 1

    use_case = ConvertPdfToImagesUseCase(
        repository, PdfToImageService(), paths
    )

    expected_pages = [
        len(request.page_numbers)
        if single and request.page_numbers
        else read_pdf_page_count(source)
        for source in sources
    ]
    grand_total = max(1, sum(expected_pages))

    documents: list[Document] = []
    finished_pages = 0

    for source, expected in zip(sources, expected_pages):
        name = (
            request.output_name
            if single and request.output_name
            else Path(source).stem
        )

        label = Path(source).name

        def on_page(
            count: int,
            base: int = finished_pages,
            label: str = label,
        ) -> None:
            progress(min(99, (base + count) / grand_total * 100), label)

        documents.extend(
            use_case.execute(
                source,
                name,
                page_numbers=request.page_numbers if single else None,
                dpi=request.dpi,
                quality=request.quality,
                on_page=on_page,
            )
        )
        finished_pages += expected
        progress(min(99, finished_pages / grand_total * 100), label)

    return documents


def convert_files(
    request: ConvertRequest,
    report: ProgressReport | None = None,
) -> list[Document]:
    """Dosya türüne göre uygun dönüştürmeyi çalıştırır.

    Uzun sürebileceği için sunum katmanı bunu arka plan iş parçacığında
    çağırır (session_scope çağrı başına kendi oturumunu açar). `report`
    verilirse `report(yüzde, metin)` ile 0-100 arası, geriye gitmeyen
    ilerleme bildirilir.
    """
    kind = detect_convert_kind(request.paths)

    if kind in ("mixed", "unsupported", "empty"):
        raise OperationError(kind)

    progress = _Progress(report)
    progress(0, "")

    try:
        with _adding_documents() as repository:
            if kind == "images_to_pdf":
                documents = _convert_images(request, repository, progress)
            elif kind == "office_to_pdf":
                documents = _convert_office(request, repository, progress)
            else:
                documents = _convert_pdf_to_images(
                    request, repository, progress
                )

    except Exception as error:
        raise _logged_failure("Dönüştürme", error) from error

    progress(100, "")

    return documents


def reveal_in_folder(path: str) -> None:
    """Dosyayı işletim sisteminin dosya yöneticisinde gösterir.

    Windows'ta dosya seçili olarak açılır; dosya yoksa klasörü açar.
    """
    target = Path(path)
    folder = target if target.is_dir() else target.parent

    if not folder.exists():
        raise OperationError("not_found", str(target))

    try:
        if sys.platform == "win32" and target.is_file():
            subprocess.Popen(f'explorer /select,"{target}"')
            return

        opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    except OSError as error:
        raise OperationError("reveal_failed", str(error)) from error

    if not opened:
        raise OperationError("reveal_failed", str(folder))


# ----------------------------------------------------------------------
# PDF düzenleme


def can_draw(path: Path) -> bool:
    """Dosya görüntüleyiciye verilebilir mi? Bazı bozuk görseller hata
    vermez, uygulamayı kapatır."""
    return is_drawable(path)


def open_editing_session(path: Path) -> EditingSession:
    """Oturumu kullanacak iş parçacığında çağrılır."""
    # Ağır görüntü kitaplıklarını yükler; açılışı geciktirmesin.
    from pdf_reme.infrastructure.pdf.editing.pdf_document_editor import (
        open_session,
    )

    return open_session(path)


@dataclass(frozen=True)
class SavedEdit:
    path: Path
    # Kütüphane dışına kaydedildiyse None.
    document_id: str | None


def save_edited_pdf(
    session: EditingSession,
    name: str,
    folder: Path | None,
    *,
    check_cancelled: Callable[[], None],
) -> SavedEdit:
    """Belgenin son halini yeni bir dosyaya yazar: kütüphaneye veya verilen
    klasöre. Klasörde aynı adda dosya varsa FileExistsError verir."""
    if folder is not None:
        path = folder / _pdf_name(name)
        session.save_as(path, check_cancelled=check_cancelled)

        return SavedEdit(path, None)

    with _adding_documents() as repository:
        documents = GeneratedDocuments(repository, AppPaths())
        path = documents.pdf_path(name)
        # Kayıt tamamlanamazsa dosya silinir; belge o zaman kaydedilmiş
        # sayılmamalıdır.
        session.save_as(
            path, marks_saved=False, check_cancelled=check_cancelled
        )
        document = documents.add_pdf(path, "pdf_edit", session.page_count)

    session.mark_saved()

    return SavedEdit(path, document.id)


def _pdf_name(name: str) -> str:
    checked = checked_file_name(name)

    return checked if checked.lower().endswith(".pdf") else f"{checked}.pdf"


def error_reason(error: Exception) -> str:
    """Düzenleme hatasının kodu; teknik ayrıntı günlüğe yazılır."""
    if isinstance(error, OperationError):
        return error.reason

    return _logged_failure("Düzenleme", error).reason


# ----------------------------------------------------------------------
# PDF Birleştir / Böl / Sıkıştır / Şifrele - Kilidi Aç
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class PdfInfo:
    """PDF hakkında hızlı bilgi; şifreli PDF'te sayfa sayısı bilinmez."""

    page_count: int | None
    size: int
    encrypted: bool
    signed: bool = False
    # PDF'in yanındaki ayrık imza dosyasının adı.
    detached_signature: str | None = None
    # Belgenin sahibi içeriğin kopyalanmasına izin vermiş mi?
    allows_copying: bool = True


def detached_signature_name(path: str) -> str | None:
    signature = find_detached_signature(Path(path))

    return signature.name if signature else None


def inspect_pdf(path: str) -> PdfInfo:
    """PDF'i şifreliyse de hata saymadan inceler (Şifreleme sayfası için)."""
    try:
        size = Path(path).stat().st_size
        detached_signature = detached_signature_name(path)
        reader = PdfReader(str(path))

        if reader.is_encrypted:
            return PdfInfo(
                None, size, True, detached_signature=detached_signature
            )

        return PdfInfo(
            read_page_count(Path(path), reader),
            size,
            False,
            signed=has_signed_field(reader),
            detached_signature=detached_signature,
        )

    except FileNotFoundError as error:
        raise OperationError("not_found", str(error)) from error

    except Exception as error:
        raise OperationError("corrupt_pdf", str(error)) from error


def resolve_encrypted_copy(path: str, password: str) -> Path:
    """Şifreli bir PDF'in düz (şifresiz) geçici kopyasını çıkarır."""
    source = Path(path)
    workspace = AppPaths().temp_dir / f"decrypted_{uuid4().hex[:10]}"
    workspace.mkdir(parents=True, exist_ok=True)
    target = unique_path(workspace, source.name)

    try:
        PdfSecurityService().decrypt(source, target, password)
    except Exception as error:
        shutil.rmtree(workspace, ignore_errors=True)
        raise _operation_error_from(error) from error

    return target


def allows_copying(path: str, password: str) -> bool:
    try:
        return PdfSecurityService().allows_copying(path, password)
    except Exception as error:
        raise _operation_error_from(error) from error


def discard_encrypted_copy(resolved_path: Path) -> None:
    shutil.rmtree(resolved_path.parent, ignore_errors=True)


def merge_pdfs(paths: list[str], name: str) -> Document:
    if len(paths) < 2:
        raise OperationError("merge_needs_two")

    try:
        with _adding_documents() as repository:
            return MergePdfsUseCase(
                repository, PdfMergeService(), AppPaths()
            ).execute(list(paths), name)

    except Exception as error:
        raise _logged_failure("Birleştirme", error) from error


@dataclass(frozen=True)
class SplitRequest:
    """PDF bölme isteği.

    mode: "pages" (ifadedeki sayfalar bir PDF; `keep_rest` açıksa kalan
    sayfalar ikinci bir PDF) | "parts" (eşit parçalar).
    """

    path: str
    mode: str
    name: str
    expression: str = ""
    part_count: int = 0
    keep_rest: bool = True
    selected_suffix: str = "_secili"
    rest_suffix: str = "_kalan"


def _page_ranges_text(pages: list[int]) -> str:
    """[1,2,3,5] -> '1-3, 5'"""
    ranges: list[str] = []
    ordered = sorted(set(pages))
    index = 0

    while index < len(ordered):
        start = end = ordered[index]

        while index + 1 < len(ordered) and ordered[index + 1] == end + 1:
            index += 1
            end = ordered[index]

        ranges.append(str(start) if start == end else f"{start}-{end}")
        index += 1

    return ", ".join(ranges)


def split_pdf(request: SplitRequest) -> list[Document]:
    try:
        name = checked_file_name(request.name)
        total_pages = read_pdf_page_count(request.path)
        selected: list[int] = []

        if request.mode == "pages":
            selected = parse_page_selection(request.expression, total_pages)

        elif request.mode == "parts":
            if not 2 <= request.part_count <= total_pages:
                raise OperationError("invalid_parts")

        else:
            raise OperationError("invalid_input", request.mode)

        with _adding_documents() as repository:
            use_case = SplitPdfUseCase(
                repository,
                PdfSplitService(),
                PageSelectionParser(),
                AppPaths(),
            )

            if request.mode == "parts":
                return use_case.split_into_parts(
                    request.path, request.part_count, name
                )

            chosen = set(selected)
            rest = [
                page
                for page in range(1, total_pages + 1)
                if page not in chosen
            ]

            if not (request.keep_rest and rest):
                return [
                    use_case.extract_selected_pages(
                        request.path, request.expression, name
                    )
                ]

            first = use_case.extract_selected_pages(
                request.path,
                _page_ranges_text(selected),
                f"{name}{request.selected_suffix}",
            )

            second = use_case.extract_selected_pages(
                request.path,
                _page_ranges_text(rest),
                f"{name}{request.rest_suffix}",
            )

            return [first, second]

    except Exception as error:
        raise _logged_failure("Bölme", error) from error


def compress_pdf(
    path: str,
    name: str,
    options: PdfCompressionOptions,
    report: ProgressReport | None = None,
    cancellation: CancellationToken | None = None,
) -> CompressPdfResult:
    progress = _Progress(report)
    progress(0, "")

    def on_stage(
        stage: CompressionStage,
        ratio: float,
        attempt: int,
    ) -> None:
        progress(ratio * 100, _stage_text(stage, attempt))

    try:
        with _adding_documents() as repository:
            result = CompressPdfUseCase(
                repository, PdfCompressionPipeline(), AppPaths()
            ).execute(path, name, options, on_stage, cancellation)

    except Exception as error:
        raise _compression_failure(error) from error

    progress(100, "")

    return result


def analyze_for_compression(
    path: str,
    options: PdfCompressionOptions,
    cancellation: CancellationToken | None = None,
) -> CompressionForecast:
    """Belgeyi tarar ve tahmin döner. Renk modu dışında bir seçenek
    değişince `analysis` alanı `forecast_compression`a verilir; PDF
    yeniden taranmaz."""
    try:
        pipeline = PdfCompressionPipeline()

        return pipeline.forecast(
            pipeline.analyze(path, cancellation, options.color_mode),
            options,
        )

    except Exception as error:
        raise _compression_failure(error) from error


def quick_analyze_for_compression(
    path: str,
    color_mode: ColorMode,
    cancellation: CancellationToken | None = None,
) -> PdfAnalysisResult | None:
    """Birkaç sayfaya dayanan yaklaşık inceleme; gereksizse None."""
    try:
        return PdfCompressionPipeline().quick_analyze(
            path, color_mode, cancellation
        )

    except Exception as error:
        raise _compression_failure(error) from error


def forecast_compression(
    analysis: PdfAnalysisResult,
    options: PdfCompressionOptions,
) -> CompressionForecast:
    return PdfCompressionPipeline().forecast(analysis, options)


def _stage_text(stage: CompressionStage, attempt: int) -> str:
    tr = get_language_manager().tr
    text = tr(f"compress.stage.{stage.value}")

    # İlk denemede numara yazılmaz: başka deneme olacağı bilinmez.
    if attempt > 1:
        return tr("compress.stage.attempt").format(
            stage=text,
            attempt=attempt,
        )

    return text


def _compression_failure(error: Exception) -> OperationError:
    return _logged_failure("Sıkıştırma", error)


def _logged_failure(operation: str, error: Exception) -> OperationError:
    """Hatayı koda çevirir ve teknik ayrıntıyı kaydeder."""
    failure = _operation_error_from(error)

    if failure.reason != "cancelled":
        _log_failure(operation, failure.reason, error)

    return failure


def _log_failure(operation: str, reason: str, error: Exception) -> None:
    """İleti ve dosya adı yazılmaz: ikisi de belgenin adını taşıyabilir."""
    logger.error(
        "%s başarısız: code=%s type=%s errno=%s winerror=%s\n%s",
        operation,
        reason,
        type(error).__name__,
        getattr(error, "errno", None),
        getattr(error, "winerror", None),
        "".join(traceback.format_tb(error.__traceback__)),
    )


def enhance_pdf(
    path: str,
    name: str,
    options: ScanEnhancementOptions,
    report: ProgressReport | None = None,
    cancellation: CancellationToken | None = None,
) -> EnhancePdfResult:
    # NumPy ve OpenCV yalnızca bu araç kullanılınca yüklenir.
    from pdf_reme.infrastructure.pdf.enhancement.pipeline import (
        PdfEnhancementPipeline,
    )

    progress = _Progress(report)
    progress(0, "")
    tr = get_language_manager().tr

    def on_step(stage: EnhancementStage, ratio: float, page: int) -> None:
        progress(
            ratio * 100,
            tr(f"enhance.stage.{stage.value}").format(page=page),
        )

    try:
        with _adding_documents() as repository:
            result = EnhancePdfUseCase(
                repository, PdfEnhancementPipeline(), AppPaths()
            ).execute(path, name, options, on_step, cancellation)

    except Exception as error:
        raise _enhancement_failure(error) from error

    progress(100, "")

    return result


class EnhancementPreview:
    """Açık bir belgenin önizleme oturumu. Çağrılar tek tek yapılmalıdır;
    farklı iş parçacıklarından gelebilir, aynı anda gelemez."""

    def __init__(self, path: str) -> None:
        from pdf_reme.infrastructure.pdf.enhancement.preview import (
            PdfEnhancementPreview,
        )

        try:
            self._session = PdfEnhancementPreview(path)
        except Exception as error:
            raise _enhancement_failure(error) from error

    @property
    def page_count(self) -> int:
        return self._session.page_count

    def render(
        self,
        page_number: int,
        options: ScanEnhancementOptions,
        cancellation: CancellationToken | None = None,
    ) -> PagePreview:
        """Sayfanın (1'den başlar) gerçek çıktıyla aynı yoldan üretilen
        öncesi ve sonrası. `options.pages` dikkate alınmaz."""
        try:
            return self._session.render(page_number, options, cancellation)
        except Exception as error:
            raise _enhancement_failure(error) from error

    def close(self) -> None:
        self._session.close()


def _enhancement_failure(error: Exception) -> OperationError:
    if isinstance(error, EnhancementError):
        return OperationError(
            _ENHANCEMENT_ERROR_CODES[error.reason], str(error)
        )

    return _logged_failure("İyileştirme", error)


@dataclass(frozen=True)
class BatesFailure:
    path: str
    reason: str


@dataclass(frozen=True)
class BatesResult:
    numbered: tuple[NumberedPdf, ...]
    failed: tuple[BatesFailure, ...]
    # Seçime giren sayfası olmayan belgeler.
    skipped: tuple[str, ...]


def number_pdfs(
    sources: Sequence[BatesSource],
    options: BatesOptions,
    report: ProgressReport | None = None,
    cancellation: CancellationToken | None = None,
) -> BatesResult:
    from pdf_reme.infrastructure.pdf.bates.pipeline import PdfBatesPipeline

    progress = _Progress(report)
    progress(0, "")

    def on_step(stage: BatesStage, index: int, ratio: float) -> None:
        progress(ratio * 100, _bates_stage_text(stage, index, len(sources)))

    try:
        with _adding_documents() as repository:
            result = NumberPdfsUseCase(
                repository, PdfBatesPipeline(), AppPaths()
            ).execute(sources, options, on_step, cancellation)

    except Exception as error:
        raise _bates_failure(error) from error

    progress(100, "")

    return BatesResult(
        result.numbered,
        tuple(
            BatesFailure(str(item.path), _bates_failure(item.error).reason)
            for item in result.failed
        ),
        tuple(str(path) for path in result.skipped),
    )


def _bates_stage_text(stage: BatesStage, index: int, count: int) -> str:
    tr = get_language_manager().tr
    text = tr(f"bates.stage.{stage.value}")

    if count == 1:
        return text

    return tr("bates.stage.document").format(
        stage=text, index=index + 1, count=count
    )


def unsupported_bates_characters(text: str, style: BatesStyle) -> str:
    """`text` içinde seçili yazı tipinin yazamadığı karakterler."""
    from pdf_reme.infrastructure.pdf.bates.font import load_fonts

    return load_fonts(style.font, style.bold).missing_characters(text)


class BatesPreview:
    """Açık bir belgenin numaralı önizlemesi. Çağrı kuralları
    `EnhancementPreview` ile aynıdır."""

    def __init__(self, path: str) -> None:
        from pdf_reme.infrastructure.pdf.bates.preview import (
            PdfBatesPreview,
        )

        try:
            self._session = PdfBatesPreview(path)
        except Exception as error:
            raise _bates_failure(error) from error

    @property
    def page_count(self) -> int:
        return self._session.page_count

    def render(
        self,
        page_number: int,
        request: BatesPreviewRequest,
        cancellation: CancellationToken | None = None,
    ) -> BatesPreviewResult:
        try:
            return self._session.render(page_number, request, cancellation)
        except PDF_OBJECT_ERRORS as error:
            raise OperationError("corrupt_pdf", str(error)) from error
        except Exception as error:
            raise _bates_failure(error) from error

    def close(self) -> None:
        self._session.close()


class BatesOverlapScan:
    """Numaraların sayfa içeriğiyle çakışması. Okunan sayfalar sonraki
    denetim için saklanır; aynı anda tek denetim yapılır."""

    def __init__(self) -> None:
        self._scan = None

    def scan(
        self,
        documents: Sequence[tuple[str, DocumentNumbers]],
        options: BatesOptions,
        cancellation: CancellationToken,
    ) -> OverlapReport:
        from pdf_reme.infrastructure.pdf.bates.overlap_scan import (
            PdfOverlapScan,
        )

        if self._scan is None:
            self._scan = PdfOverlapScan()

        return self._scan.scan(documents, options, cancellation)


def _bates_failure(error: Exception) -> OperationError:
    if isinstance(error, BatesError):
        return OperationError(_BATES_ERROR_CODES[error.reason], str(error))

    return _logged_failure("Numaralandırma", error)


def encrypt_pdf(
    path: str,
    name: str,
    password: str,
    owner_password: str = "",
) -> EncryptedCopy:
    try:
        with _adding_documents() as repository:
            return EncryptPdfUseCase(
                repository, PdfSecurityService(), AppPaths()
            ).execute(
                path,
                name,
                password,
                owner_password=owner_password or None,
            )

    except Exception as error:
        raise _logged_failure("Şifreleme", error) from error


def trash_unencrypted_copy(source: str, encrypted: EncryptedCopy) -> bool:
    """Kaynak kütüphanedeyse çöpe taşır; değilse yapılacak iş yoktur."""
    try:
        document = find_active_document_by_path(source)

        if document is None:
            return False

        with _trash() as trash:
            EncryptionCleanup(Path(source), encrypted).trash_library_copy(
                trash, document.id
            )

    except Exception as error:
        raise _logged_failure("Şifreleme temizliği", error) from error

    return True


def remove_unencrypted_source(source: str, encrypted: EncryptedCopy) -> None:
    cleanup = EncryptionCleanup(Path(source), encrypted)

    try:
        document = find_active_document_by_path(source)

        if document is None:
            cleanup.remove_source()
            return

        # Dosyası silinen belgenin kaydı da kalkar. Çöpe taşıma ayrı kaydedilir;
        # silme yarıda kalırsa belge çöpte durur.
        with _trash() as trash:
            cleanup.trash_library_copy(trash, document.id)

        with _trash() as trash:
            cleanup.delete_trashed_copy(trash, document.id)

    except Exception as error:
        raise _logged_failure("Şifreleme temizliği", error) from error


def decrypt_pdf(path: str, name: str, password: str) -> Document:
    try:
        with _adding_documents() as repository:
            return DecryptPdfUseCase(
                repository, PdfSecurityService(), AppPaths()
            ).execute(path, name, password)

    except Exception as error:
        raise _operation_error_from(error) from error


# Ayarlar: depolama özeti ve bakım.
@dataclass(frozen=True)
class StorageSummary:
    data_dir: str
    logs_dir: str
    library_bytes: int
    library_files: int
    trash_count: int
    temp_bytes: int


# Bu süreden yeni geçici girdiler (ör. açık bir düzenleme çalışma klasörü)
# temizlemede korunur.
_TEMP_MIN_AGE_SECONDS = 24 * 60 * 60


def _directory_usage(directory: Path) -> tuple[int, int]:
    """(toplam bayt, dosya sayısı); okunamayan girdiler yok sayılır."""
    total = 0
    count = 0

    if not directory.exists():
        return 0, 0

    for entry in directory.rglob("*"):
        try:
            if entry.is_file():
                total += entry.stat().st_size
                count += 1

        except OSError:
            continue

    return total, count


def storage_summary() -> StorageSummary:
    paths = AppPaths()

    library_bytes, library_files = _directory_usage(paths.library_dir)
    temp_bytes = sum(
        _directory_usage(directory)[0]
        for directory in (paths.temp_dir, paths.cache_dir)
    )

    return StorageSummary(
        data_dir=str(paths.data_dir),
        logs_dir=str(paths.logs_dir),
        library_bytes=library_bytes,
        library_files=library_files,
        trash_count=len(fetch_trashed()),
        temp_bytes=temp_bytes,
    )


def clear_temp_files(
    min_age_seconds: float = _TEMP_MIN_AGE_SECONDS,
) -> int:
    """Geçici/önbellek klasörlerinde eski girdileri siler; boşalan bayt döner."""
    paths = AppPaths()
    now = time.time()
    freed = 0

    for directory in (paths.temp_dir, paths.cache_dir):
        if not directory.exists():
            continue

        for entry in directory.iterdir():
            try:
                if now - entry.stat().st_mtime < min_age_seconds:
                    continue

                if entry.is_dir():
                    size, _count = _directory_usage(entry)
                    shutil.rmtree(entry, ignore_errors=True)

                    if entry.exists():
                        continue

                else:
                    size = entry.stat().st_size
                    entry.unlink()

                freed += size

            except OSError:
                continue

    return freed


def open_folder(path: str) -> None:
    """Klasörü işletim sisteminin dosya yöneticisinde açar."""
    folder = Path(path)

    if not folder.is_dir():
        raise OperationError("not_found", str(folder))

    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
        raise OperationError("reveal_failed", str(folder))
