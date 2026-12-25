from pathlib import Path

from pdf_reme.application.services.generated_documents import (
    GeneratedDocuments,
)
from pdf_reme.domain.repositories.document_repository import DocumentRepository
from pdf_reme.infrastructure.conversion.image_to_pdf_service import (
    ImageToPdfService,
)
from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.shared.paths.app_paths import AppPaths


class ConvertImagesToPdfUseCase:
    def __init__(
        self,
        repository: DocumentRepository,
        conversion_service: ImageToPdfService,
        paths: AppPaths,
    ) -> None:
        self._documents = GeneratedDocuments(repository, paths)
        self._conversion_service = conversion_service

    def execute(
        self,
        image_paths: list[str | Path],
        display_name: str,
    ) -> Document:
        output_path = self._documents.pdf_path(display_name)
        self._conversion_service.create(
            image_paths=image_paths, output_path=output_path
        )

        return self._documents.add_pdf(output_path, "images_to_pdf")
