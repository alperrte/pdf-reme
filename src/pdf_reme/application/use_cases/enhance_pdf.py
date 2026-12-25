from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.enhancement.options import (
    ScanEnhancementOptions,
)
from pdf_reme.application.enhancement.progress import (
    EnhancementProgress,
)
from pdf_reme.application.enhancement.result import (
    EnhancementOutcome,
)
from pdf_reme.application.services.generated_documents import (
    GeneratedDocuments,
)
from pdf_reme.domain.repositories.document_repository import (
    DocumentRepository,
)
from pdf_reme.infrastructure.database.models.document import (
    Document,
)
from pdf_reme.shared.paths.app_paths import AppPaths

if TYPE_CHECKING:
    from pdf_reme.infrastructure.pdf.enhancement.pipeline import (
        PdfEnhancementPipeline,
    )


@dataclass(frozen=True)
class EnhancePdfResult:
    document: Document
    outcome: EnhancementOutcome


class EnhancePdfUseCase:
    def __init__(
        self,
        repository: DocumentRepository,
        pipeline: PdfEnhancementPipeline,
        paths: AppPaths,
    ) -> None:
        self._pipeline = pipeline
        self._documents = GeneratedDocuments(repository, paths)

    def execute(
        self,
        input_path: str | Path,
        display_name: str,
        options: ScanEnhancementOptions,
        progress: EnhancementProgress | None = None,
        cancellation: CancellationToken | None = None,
    ) -> EnhancePdfResult:
        output_path = self._documents.pdf_path(display_name)
        outcome = self._pipeline.enhance(
            input_path, output_path, options, progress, cancellation
        )

        document = self._documents.add_pdf(
            output_path,
            f"pdf_enhance_{options.profile.value}",
            outcome.page_count,
        )

        return EnhancePdfResult(document, outcome)
