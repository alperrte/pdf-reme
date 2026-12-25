from pathlib import Path

from pdf_reme.application.services.generated_documents import (
    GeneratedDocuments,
)
from pdf_reme.domain.repositories.document_repository import DocumentRepository
from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.infrastructure.pdf.pdf_merge_service import PdfMergeService
from pdf_reme.shared.paths.app_paths import AppPaths


class MergePdfsUseCase:
    def __init__(
        self,
        repository: DocumentRepository,
        merge_service: PdfMergeService,
        paths: AppPaths,
    ) -> None:
        self._documents = GeneratedDocuments(repository, paths)
        self._merge_service = merge_service

    def execute(
        self,
        input_paths: list[str | Path],
        display_name: str,
    ) -> Document:
        output_path = self._documents.pdf_path(display_name)
        self._merge_service.merge(
            input_paths=input_paths, output_path=output_path
        )

        return self._documents.add_pdf(output_path, "merge")
