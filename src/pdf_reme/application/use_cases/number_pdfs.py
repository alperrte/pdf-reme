from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from pdf_reme.application.bates.errors import (
    BatesError,
    BatesErrorReason,
)
from pdf_reme.application.bates.options import BatesOptions
from pdf_reme.application.bates.plan import DocumentNumbers, plan_numbers
from pdf_reme.application.bates.progress import BatesStage
from pdf_reme.application.bates.result import BatesOutcome
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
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
from pdf_reme.infrastructure.pdf.staged_output import all_or_nothing
from pdf_reme.shared.paths.app_paths import AppPaths

if TYPE_CHECKING:
    from pdf_reme.infrastructure.pdf.bates.pipeline import PdfBatesPipeline


@dataclass(frozen=True)
class BatesSource:
    path: str | Path
    # Çıktının adı.
    display_name: str
    page_count: int


@dataclass(frozen=True)
class NumberedPdf:
    document: Document
    outcome: BatesOutcome


@dataclass(frozen=True)
class FailedPdf:
    path: str | Path
    error: Exception


@dataclass(frozen=True)
class NumberPdfsResult:
    numbered: tuple[NumberedPdf, ...]
    failed: tuple[FailedPdf, ...]
    # Seçime giren sayfası olmayan belgeler.
    skipped: tuple[str | Path, ...]


# (aşama, belgenin sırası, işin bütününe göre 0-1 oran)
BatesBatchProgress = Callable[[BatesStage, int, float], None]


class NumberPdfsUseCase:
    def __init__(
        self,
        repository: DocumentRepository,
        pipeline: PdfBatesPipeline,
        paths: AppPaths,
    ) -> None:
        self._pipeline = pipeline
        self._documents = GeneratedDocuments(repository, paths)

    def execute(
        self,
        sources: Sequence[BatesSource],
        options: BatesOptions,
        progress: BatesBatchProgress | None = None,
        cancellation: CancellationToken | None = None,
    ) -> NumberPdfsResult:
        """Belgeler verilen sırayla numaralanır. Biri başarısız olursa
        numaraları boş kalır, ötekiler sürer. İptalde ve kayıt hatasında
        bu işin yayınladığı hiçbir dosya kalmaz."""
        plan = plan_numbers([item.page_count for item in sources], options)

        if not any(numbers.values for numbers in plan):
            raise BatesError(
                BatesErrorReason.NOTHING_TO_NUMBER,
                "Seçilen sayfalar belgelerde yok.",
            )

        with all_or_nothing() as files:
            published, failed = self._number_all(
                sources,
                plan,
                options,
                files,
                progress or (lambda stage, index, ratio: None),
                cancellation or CancellationToken(),
            )
            # Kayıtlar en sonda eklenir: yarıda kalan işten kayıt doğmaz.
            numbered = tuple(
                NumberedPdf(
                    self._documents.add_pdf(
                        outcome.output_path, "pdf_bates", outcome.page_count
                    ),
                    outcome,
                )
                for outcome in published
            )

        return NumberPdfsResult(
            numbered,
            tuple(failed),
            tuple(
                source.path
                for source, numbers in zip(sources, plan)
                if not numbers.values
            ),
        )

    def _number_all(
        self,
        sources: Sequence[BatesSource],
        plan: Sequence[DocumentNumbers],
        options: BatesOptions,
        files: list[Path],
        progress: BatesBatchProgress,
        cancellation: CancellationToken,
    ) -> tuple[list[BatesOutcome], list[FailedPdf]]:
        published = []
        failed = []
        total = sum(len(numbers.values) for numbers in plan)
        done = 0

        for index, (source, numbers) in enumerate(zip(sources, plan)):
            size = len(numbers.values)

            if not size:
                continue

            def report(
                stage: BatesStage,
                ratio: float,
                index: int = index,
                before: int = done,
                size: int = size,
            ) -> None:
                progress(stage, index, (before + size * ratio) / total)

            try:
                outcome = self._pipeline.number(
                    source.path,
                    self._documents.pdf_path(source.display_name),
                    numbers,
                    options,
                    report,
                    cancellation,
                )
            except CompressionCancelled:
                raise
            except Exception as error:
                if len(sources) == 1:
                    raise

                failed.append(FailedPdf(source.path, error))
            else:
                published.append(outcome)
                files.append(outcome.output_path)

            done += size

        return published, failed
