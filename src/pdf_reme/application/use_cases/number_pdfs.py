from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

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
from pdf_reme.domain.repositories.document_repository import (
    DocumentRepository,
)
from pdf_reme.infrastructure.database.models.document import (
    Document,
)
from pdf_reme.infrastructure.filesystem.file_hash import (
    calculate_sha256,
)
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
        self._repository = repository
        self._pipeline = pipeline
        self._paths = paths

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
        file_names = [_file_name(source.display_name) for source in sources]
        plan = plan_numbers([item.page_count for item in sources], options)

        if not any(numbers.values for numbers in plan):
            raise BatesError(
                BatesErrorReason.NOTHING_TO_NUMBER,
                "Seçilen sayfalar belgelerde yok.",
            )

        published: list[BatesOutcome] = []

        try:
            failed = self._number_all(
                sources,
                file_names,
                plan,
                options,
                published,
                progress or (lambda stage, index, ratio: None),
                cancellation or CancellationToken(),
            )
            # Kayıtlar en sonda eklenir: yarıda kalan işten kayıt doğmaz.
            numbered = tuple(self._record(outcome) for outcome in published)
        except BaseException:
            for outcome in published:
                # Dosya kilitliyse asıl hata yine de iletilir.
                with suppress(OSError):
                    outcome.output_path.unlink()

            raise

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
        file_names: Sequence[str],
        plan: Sequence[DocumentNumbers],
        options: BatesOptions,
        published: list[BatesOutcome],
        progress: BatesBatchProgress,
        cancellation: CancellationToken,
    ) -> list[FailedPdf]:
        failed = []
        total = sum(len(numbers.values) for numbers in plan)
        done = 0

        for index, (source, file_name, numbers) in enumerate(
            zip(sources, file_names, plan)
        ):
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
                published.append(
                    self._pipeline.number(
                        source.path,
                        self._output_path(file_name),
                        numbers,
                        options,
                        report,
                        cancellation,
                    )
                )
            except CompressionCancelled:
                raise
            except Exception as error:
                if len(sources) == 1:
                    raise

                failed.append(FailedPdf(source.path, error))

            done += size

        return failed

    def _record(self, outcome: BatesOutcome) -> NumberedPdf:
        output_path = outcome.output_path
        document = self._repository.add(
            Document(
                display_name=output_path.name,
                stored_path=str(output_path),
                original_path=None,
                document_type="pdf",
                library_section="generated",
                generation_type="pdf_bates",
                sha256=calculate_sha256(output_path),
                file_size=output_path.stat().st_size,
                page_count=outcome.page_count,
                is_favorite=False,
                status="active",
            )
        )

        return NumberedPdf(document, outcome)

    def _output_path(self, file_name: str) -> Path:
        directory = self._paths.generated_dir
        directory.mkdir(parents=True, exist_ok=True)
        requested = directory / file_name

        if not requested.exists():
            return requested

        return directory / (
            f"{requested.stem}_{uuid4().hex[:8]}{requested.suffix}"
        )


def _file_name(display_name: str) -> str:
    name = display_name.strip()

    if not name:
        raise ValueError("Çıktı dosya adı gereklidir.")

    if "/" in name or "\\" in name or Path(name).name != name:
        raise ValueError("Dosya adı klasör yolu içeremez.")

    return name if name.lower().endswith(".pdf") else f"{name}.pdf"
