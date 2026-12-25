from collections.abc import Callable
from itertools import islice
from pathlib import Path

from pdf_reme.domain.repositories.document_repository import (
    DocumentRepository,
)
from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.shared.clock import local_now


def _stored_file_exists(document: Document) -> bool:
    """Belgenin fiziksel dosyası hâlâ diskte mi.

    Uygulama dışından (Gezgin, OneDrive senkronu vb.) silinmiş/taşınmış
    dosyaların DB kaydı "active" kalmaya devam edebilir; bu belgeleri
    kütüphane listelerinden (kütüphane sayfası, favoriler, son kullanılanlar,
    araç sayfalarındaki "Kütüphaneden Seç" penceresi) gizlemek için tüm
    listeleme metotlarında bu kontrol uygulanır -- DB kaydına dokunulmaz,
    yalnızca görünürlük filtrelenir.
    """
    try:
        return Path(document.stored_path).is_file()
    except OSError:
        return False


class LibraryService:
    def __init__(self, repository: DocumentRepository) -> None:
        self.repository = repository

    def get_active_documents(self) -> list[Document]:
        return self._active_documents(lambda document: True)

    def get_uploaded_documents(self) -> list[Document]:
        return self._active_documents(
            lambda document: document.library_section == "imported"
        )

    def get_generated_documents(self) -> list[Document]:
        return self._active_documents(
            lambda document: document.library_section == "generated"
        )

    def get_favorites(self) -> list[Document]:
        return self._active_documents(lambda document: document.is_favorite)

    def _active_documents(
        self, matches: Callable[[Document], bool]
    ) -> list[Document]:
        return [
            document
            for document in self.repository.get_all()
            if document.status == "active"
            and matches(document)
            and _stored_file_exists(document)
        ]

    def get_recent_documents(
        self,
        limit: int = 10,
    ) -> list[Document]:
        documents = sorted(
            (
                document
                for document in self.repository.get_all()
                if document.status == "active"
                and document.last_opened_at is not None
            ),
            key=lambda document: document.last_opened_at,
            reverse=True,
        )

        # Diske yalnızca liste dolana kadar bakılır.
        return list(islice(filter(_stored_file_exists, documents), limit))

    def toggle_favorite(self, document_id: str) -> Document:
        document = self.repository.get_by_id(document_id)

        if document is None:
            raise ValueError("Belge bulunamadı.")

        document.is_favorite = not document.is_favorite

        return self.repository.update(document)


    def mark_as_opened(self, document_id: str) -> Document:
        document = self.repository.get_by_id(document_id)

        if document is None:
            raise ValueError("Belge bulunamadı.")

        document.last_opened_at = local_now()

        return self.repository.update(document)
