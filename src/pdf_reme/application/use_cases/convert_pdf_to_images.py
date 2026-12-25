from collections.abc import Callable
from pathlib import Path

from pdf_reme.application.services.generated_documents import (
    GeneratedDocuments,
)
from pdf_reme.domain.repositories.document_repository import DocumentRepository
from pdf_reme.infrastructure.conversion.pdf_to_image_service import (
    PdfToImageService,
)
from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.shared.paths.app_paths import AppPaths


class ConvertPdfToImagesUseCase:
    def __init__(
        self,
        repository: DocumentRepository,
        conversion_service: PdfToImageService,
        paths: AppPaths,
    ) -> None:
        self._documents = GeneratedDocuments(repository, paths)
        self._conversion_service = conversion_service
        self._output_dir = paths.generated_dir

    def execute(
        self,
        input_path: str | Path,
        base_name: str,
        page_numbers: list[int] | None = None,
        dpi: int = 150,
        quality: int = 90,
        on_page: Callable[[int], None] | None = None,
    ) -> list[Document]:
        return self._documents.add_all(
            self._conversion_service.convert_to_jpg(
                input_path=input_path,
                output_dir=self._output_dir,
                base_name=self._documents.series_stem(base_name, ".jpg"),
                page_numbers=page_numbers,
                dpi=dpi,
                quality=quality,
                on_page=on_page,
            ),
            "pdf_to_jpg",
        )
