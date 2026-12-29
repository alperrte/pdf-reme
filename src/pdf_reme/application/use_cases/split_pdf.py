from pathlib import Path

from pypdf import PdfReader

from pdf_reme.application.services.generated_documents import (
    GeneratedDocuments,
)
from pdf_reme.application.services.page_selection_parser import (
    PageSelectionParser,
)
from pdf_reme.domain.repositories.document_repository import DocumentRepository
from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.infrastructure.pdf.page_count import read_page_count
from pdf_reme.infrastructure.pdf.pdf_split_service import PdfSplitService
from pdf_reme.shared.paths.app_paths import AppPaths


class SplitPdfUseCase:
    def __init__(
        self,
        repository: DocumentRepository,
        split_service: PdfSplitService,
        parser: PageSelectionParser,
        paths: AppPaths,
    ) -> None:
        self._documents = GeneratedDocuments(repository, paths)
        self._split_service = split_service
        self._parser = parser
        self._output_dir = paths.generated_dir

    def extract_selected_pages(
        self,
        input_path: str | Path,
        page_expression: str,
        display_name: str,
    ) -> Document:
        source_path = Path(input_path)
        output_path = self._documents.pdf_path(display_name)
        reader = PdfReader(str(source_path))

        if reader.is_encrypted:
            raise ValueError(f"Şifreli PDF bölünemez: {source_path.name}")

        selected_pages = self._parser.parse(
            expression=page_expression,
            total_pages=read_page_count(source_path, reader),
        )
        self._split_service.extract_pages(
            input_path=source_path,
            page_numbers=selected_pages,
            output_path=output_path,
        )

        return self._documents.add_pdf(output_path, "split_extract")

    def split_into_parts(
        self,
        input_path: str | Path,
        part_count: int,
        base_name: str,
    ) -> list[Document]:
        return self._documents.add_all(
            self._split_service.split_into_parts(
                input_path=Path(input_path),
                part_count=part_count,
                output_dir=self._output_dir,
                base_name=self._documents.series_stem(base_name, ".pdf"),
            ),
            "split_parts",
        )

    def split_by_groups(
        self,
        input_path: str | Path,
        page_groups: list[list[int]],
        base_name: str,
    ) -> list[Document]:
        return self._documents.add_all(
            self._split_service.split_by_groups(
                input_path=Path(input_path),
                page_groups=page_groups,
                output_dir=self._output_dir,
                base_name=self._documents.series_stem(base_name, ".pdf"),
            ),
            "split_groups",
        )
