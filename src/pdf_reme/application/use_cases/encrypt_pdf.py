from dataclasses import dataclass
from pathlib import Path

from pdf_reme.application.services.generated_documents import (
    GeneratedDocuments,
)
from pdf_reme.domain.repositories.document_repository import DocumentRepository
from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.infrastructure.pdf.pdf_security_service import (
    PdfSecurityService,
)
from pdf_reme.shared.paths.app_paths import AppPaths


@dataclass(frozen=True)
class EncryptedCopy:
    document: Document
    # Temizlik yalnızca kaynak bu içerikteyse yapılır.
    source_sha256: str


class EncryptPdfUseCase:
    def __init__(
        self,
        repository: DocumentRepository,
        security_service: PdfSecurityService,
        paths: AppPaths,
    ) -> None:
        self._documents = GeneratedDocuments(repository, paths)
        self._security_service = security_service

    def execute(
        self,
        input_path: str | Path,
        display_name: str,
        password: str,
        owner_password: str | None = None,
    ) -> EncryptedCopy:
        output_path = self._documents.pdf_path(display_name)
        result = self._security_service.encrypt(
            input_path=input_path,
            output_path=output_path,
            password=password,
            owner_password=owner_password,
        )

        return EncryptedCopy(
            self._documents.add_pdf(
                output_path, "pdf_encrypt", result.page_count
            ),
            result.source_sha256,
        )
