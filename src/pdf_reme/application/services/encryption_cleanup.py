"""Şifreleme sonrasında, kullanıcı isterse, şifresiz kaynağın kaldırılması."""

from enum import Enum
from pathlib import Path

from pdf_reme.application.services.trash_service import TrashService
from pdf_reme.application.use_cases.encrypt_pdf import EncryptedCopy
from pdf_reme.infrastructure.filesystem.file_hash import calculate_sha256


class CleanupRefusal(str, Enum):
    SOURCE_CHANGED = "cleanup_source_changed"
    COPY_CHANGED = "cleanup_copy_changed"


class CleanupRefusedError(RuntimeError):
    def __init__(self, reason: CleanupRefusal) -> None:
        super().__init__("Şifresiz kaynağa dokunulmadı.")
        self.reason = reason


class EncryptionCleanup:
    """Her adım, şifreli kopya yerinde ve kaynak şifrelenen içerikteyse
    çalışır; yolda artık başka bir dosya duruyorsa ona dokunulmaz."""

    def __init__(self, source: Path, encrypted: EncryptedCopy) -> None:
        self._source = source
        self._encrypted = encrypted

    def trash_library_copy(self, trash: TrashService, document_id: str) -> None:
        self._require_unchanged()
        trash.move_to_trash(document_id)

    def remove_source(self) -> None:
        self._require_unchanged()
        self._source.unlink()

    def _require_unchanged(self) -> None:
        copy = self._encrypted.document

        if not _has_content(Path(copy.stored_path), copy.sha256):
            raise CleanupRefusedError(CleanupRefusal.COPY_CHANGED)

        if not _has_content(self._source, self._encrypted.source_sha256):
            raise CleanupRefusedError(CleanupRefusal.SOURCE_CHANGED)


def _has_content(path: Path, sha256: str) -> bool:
    try:
        return calculate_sha256(path) == sha256
    except FileNotFoundError:
        return False
