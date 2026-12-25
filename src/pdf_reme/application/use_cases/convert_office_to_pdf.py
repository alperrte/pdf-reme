from pathlib import Path

from pdf_reme.application.services.generated_documents import (
    GeneratedDocuments,
)
from pdf_reme.domain.repositories.document_repository import DocumentRepository
from pdf_reme.infrastructure.conversion.office_to_pdf_service import (
    OfficeToPdfService,
)
from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.shared.paths.app_paths import AppPaths

_GENERATION_TYPES = {
    ".doc": "word_to_pdf",
    ".docx": "word_to_pdf",
    ".ppt": "powerpoint_to_pdf",
    ".pptx": "powerpoint_to_pdf",
    ".xls": "excel_to_pdf",
    ".xlsx": "excel_to_pdf",
}


class ConvertOfficeToPdfUseCase:
    def __init__(
        self,
        repository: DocumentRepository,
        conversion_service: OfficeToPdfService,
        paths: AppPaths,
    ) -> None:
        self._documents = GeneratedDocuments(repository, paths)
        self._conversion_service = conversion_service

    def execute(
        self,
        input_path: str | Path,
        display_name: str,
    ) -> Document:
        source_path = Path(input_path)
        output_path = self._documents.pdf_path(display_name)
        generation_type = _GENERATION_TYPES.get(source_path.suffix.lower())

        if generation_type is None:
            raise ValueError("Desteklenmeyen Office dosya türü.")

        self._conversion_service.convert(
            input_path=source_path, output_path=output_path
        )

        return self._documents.add_pdf(output_path, generation_type)
