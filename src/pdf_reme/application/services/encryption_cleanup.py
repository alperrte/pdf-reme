"""Şifreleme sonrasında, kullanıcı isterse, şifresiz kaynağın kaldırılması."""

from enum import Enum
from pathlib import Path

from pdf_reme.application.services.trash_service import TrashService
from pdf_reme.application.use_cases.encrypt_pdf import EncryptedCopy
from pdf_reme.infrastructure.filesystem.file_hash import calculate_sha256
from pdf_reme.infrastructure.filesystem.file_names import (
    shortened_stem,
    unique_stem,
)


class CleanupRefusal(str, Enum):
    SOURCE_CHANGED = "cleanup_source_changed"
    COPY_CHANGED = "cleanup_copy_changed"
    KEPT_IN_TRASH = "cleanup_kept_in_trash"
    KEPT_RENAMED = "cleanup_kept_renamed"


class CleanupRefusedError(RuntimeError):
    def __init__(self, reason: CleanupRefusal) -> None:
        super().__init__("Şifresiz kaynak silinmedi.")
        self.reason = reason


class EncryptionCleanup:
    """Her adım, şifreli kopya yerinde ve kaynak şifrelenen içerikteyse
    çalışır; yolda artık başka bir dosya duruyorsa ona dokunulmaz."""

    def __init__(self, source: Path, encrypted: EncryptedCopy) -> None:
        self._source = source
        self._encrypted = encrypted

    def trash_library_copy(self, trash: TrashService, document_id: str) -> None:
        self._require_unchanged()
        self._source = Path(trash.move_to_trash(document_id).stored_path)

    def delete_trashed_copy(self, trash: TrashService, document_id: str) -> None:
        """Çöpe taşınan dosyayı yeniden doğrulayıp siler; olmazsa orada kalır."""
        try:
            self._require_unchanged()
            trash.permanently_delete(document_id)
        except (CleanupRefusedError, OSError) as error:
            if not self._source.exists():
                raise

            raise CleanupRefusedError(CleanupRefusal.KEPT_IN_TRASH) from error

    def remove_source(self) -> None:
        """Dosya aynı klasörde yeni ad alır, o adla doğrulanır ve silinir.

        Eski yola bu sırada başka bir dosya yazılırsa o dosya silinmez.
        """
        self._require_unchanged()

        original = self._source
        stem = shortened_stem(original.parent, original.stem, original.suffix)
        self._source = original.rename(
            original.with_name(f"{unique_stem(stem)}{original.suffix}")
        )

        try:
            self._require_unchanged()
            self._source.unlink()
        except Exception:
            self._put_back(original)
            raise

    def _put_back(self, original: Path) -> None:
        if not self._source.exists():
            return

        try:
            # Windows'ta `rename` var olan hedefi ezmez; diğerlerinde ezer.
            if original.exists():
                raise FileExistsError(original)

            self._source.rename(original)
        except OSError as error:
            raise CleanupRefusedError(CleanupRefusal.KEPT_RENAMED) from error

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
