from collections.abc import Callable
from pathlib import Path

from pdf_reme.application.services.generated_documents import (
    GeneratedDocuments,
)
from pdf_reme.domain.repositories.document_repository import DocumentRepository
from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.infrastructure.pdf.pdf_page_edit_service import (
    PdfPageEditService,
)
from pdf_reme.shared.paths.app_paths import AppPaths


class EditPdfPagesUseCase:
    def __init__(
        self,
        repository: DocumentRepository,
        page_edit_service: PdfPageEditService,
        paths: AppPaths,
    ) -> None:
        self._documents = GeneratedDocuments(repository, paths)
        self._page_edit_service = page_edit_service

    def reorder_pages(
        self,
        input_path: str | Path,
        page_order: list[int],
        display_name: str,
    ) -> Document:
        return self._save(
            self._page_edit_service.reorder_pages,
            "page_reorder",
            display_name,
            input_path=input_path,
            page_order=page_order,
        )

    def swap_pages(
        self,
        input_path: str | Path,
        first_page: int,
        second_page: int,
        display_name: str,
    ) -> Document:
        return self._save(
            self._page_edit_service.swap_pages,
            "page_swap",
            display_name,
            input_path=input_path,
            first_page=first_page,
            second_page=second_page,
        )

    def delete_pages(
        self,
        input_path: str | Path,
        page_numbers: list[int],
        display_name: str,
    ) -> Document:
        return self._save(
            self._page_edit_service.delete_pages,
            "page_delete",
            display_name,
            input_path=input_path,
            page_numbers=page_numbers,
        )

    def rotate_pages(
        self,
        input_path: str | Path,
        page_numbers: list[int],
        degrees: int,
        display_name: str,
    ) -> Document:
        return self._save(
            self._page_edit_service.rotate_pages,
            "page_rotate",
            display_name,
            input_path=input_path,
            page_numbers=page_numbers,
            degrees=degrees,
        )

    def duplicate_pages(
        self,
        input_path: str | Path,
        page_numbers: list[int],
        display_name: str,
    ) -> Document:
        return self._save(
            self._page_edit_service.duplicate_pages,
            "page_duplicate",
            display_name,
            input_path=input_path,
            page_numbers=page_numbers,
        )

    def insert_pages(
        self,
        input_path: str | Path,
        insert_pdf_path: str | Path,
        source_page_numbers: list[int],
        after_page: int,
        display_name: str,
    ) -> Document:
        return self._save(
            self._page_edit_service.insert_pages,
            "page_insert",
            display_name,
            input_path=input_path,
            insert_pdf_path=insert_pdf_path,
            source_page_numbers=source_page_numbers,
            after_page=after_page,
        )

    def insert_blank_page(
        self,
        input_path: str | Path,
        after_page: int,
        display_name: str,
    ) -> Document:
        return self._save(
            self._page_edit_service.insert_blank_page,
            "page_blank_insert",
            display_name,
            input_path=input_path,
            after_page=after_page,
        )

    def _save(
        self,
        operation: Callable[..., Path],
        generation_type: str,
        display_name: str,
        **arguments: object,
    ) -> Document:
        output_path = self._documents.pdf_path(display_name)
        operation(output_path=output_path, **arguments)

        return self._documents.add_pdf(output_path, generation_type)
