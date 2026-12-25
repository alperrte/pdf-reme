from dataclasses import dataclass
from pathlib import Path

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.options import (
    PdfCompressionOptions,
)
from pdf_reme.application.compression.progress import (
    ProgressCallback,
)
from pdf_reme.application.compression.result import (
    CompressionOutcome,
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
from pdf_reme.infrastructure.pdf.pdf_compression_pipeline import (
    PdfCompressionPipeline,
)
from pdf_reme.shared.paths.app_paths import AppPaths


@dataclass(frozen=True)
class CompressPdfResult:
    document: Document
    outcome: CompressionOutcome


class CompressPdfUseCase:
    def __init__(
        self,
        repository: DocumentRepository,
        pipeline: PdfCompressionPipeline,
        paths: AppPaths,
    ) -> None:
        self._pipeline = pipeline
        self._documents = GeneratedDocuments(repository, paths)

    def execute(
        self,
        input_path: str | Path,
        display_name: str,
        options: PdfCompressionOptions,
        progress: ProgressCallback | None = None,
        cancellation: CancellationToken | None = None,
    ) -> CompressPdfResult:
        output_path = self._documents.pdf_path(display_name)
        outcome = self._pipeline.compress(
            input_path,
            output_path,
            options,
            cancellation,
            progress,
        )

        document = self._documents.add_pdf(
            output_path,
            f"pdf_compress_{options.profile.value}",
            outcome.page_count,
        )

        return CompressPdfResult(document, outcome)
