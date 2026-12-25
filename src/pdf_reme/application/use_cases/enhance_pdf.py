from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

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
        self._repository = repository
        self._pipeline = pipeline
        self._paths = paths

    def execute(
        self,
        input_path: str | Path,
        display_name: str,
        options: ScanEnhancementOptions,
        progress: EnhancementProgress | None = None,
        cancellation: CancellationToken | None = None,
    ) -> EnhancePdfResult:
        output_path = self._output_path(_file_name(display_name))
        # Temizlik bloğunun dışında: akış başarısız olduysa bu yolda
        # bizim yayınladığımız bir dosya yoktur.
        outcome = self._pipeline.enhance(
            input_path, output_path, options, progress, cancellation
        )

        try:
            document = self._repository.add(
                Document(
                    display_name=output_path.name,
                    stored_path=str(output_path),
                    original_path=None,
                    document_type="pdf",
                    library_section="generated",
                    generation_type=f"pdf_enhance_{options.profile.value}",
                    sha256=calculate_sha256(output_path),
                    file_size=output_path.stat().st_size,
                    page_count=outcome.page_count,
                    is_favorite=False,
                    status="active",
                )
            )
        except BaseException:
            # Dosya kilitliyse asıl hata yine de iletilir.
            with suppress(OSError):
                output_path.unlink()

            raise

        return EnhancePdfResult(document, outcome)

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
