from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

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
from pdf_reme.domain.repositories.document_repository import (
    DocumentRepository,
)
from pdf_reme.infrastructure.database.models.document import (
    Document,
)
from pdf_reme.infrastructure.filesystem.file_hash import (
    calculate_sha256,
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
        self.repository = repository
        self.pipeline = pipeline
        self.paths = paths

    def execute(
        self,
        input_path: str | Path,
        display_name: str,
        options: PdfCompressionOptions,
        progress: ProgressCallback | None = None,
        cancellation: CancellationToken | None = None,
    ) -> CompressPdfResult:
        output_path = self._create_output_path(
            self._validate_name(display_name)
        )

        # Temizlik bloğunun dışında: akış başarısız olduysa bu yolda
        # bizim yayınladığımız bir dosya yoktur.
        outcome = self.pipeline.compress(
            input_path,
            output_path,
            options,
            cancellation,
            progress,
        )

        try:
            document = self.repository.add(
                Document(
                    display_name=output_path.name,
                    stored_path=str(output_path),
                    original_path=None,
                    document_type="pdf",
                    library_section="generated",
                    generation_type=(
                        f"pdf_compress_{options.profile.value}"
                    ),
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

        return CompressPdfResult(document, outcome)

    def _validate_name(
        self,
        display_name: str,
    ) -> str:
        clean_name = display_name.strip()

        if not clean_name:
            raise ValueError(
                "Çıktı dosya adı gereklidir."
            )

        if (
            "/" in clean_name
            or "\\" in clean_name
            or Path(clean_name).name
            != clean_name
        ):
            raise ValueError(
                "Dosya adı klasör yolu içeremez."
            )

        if not clean_name.lower().endswith(
            ".pdf"
        ):
            clean_name += ".pdf"

        return clean_name

    def _create_output_path(
        self,
        file_name: str,
    ) -> Path:
        self.paths.generated_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        requested = (
            self.paths.generated_dir
            / file_name
        )

        if not requested.exists():
            return requested

        file_path = Path(file_name)

        return (
            self.paths.generated_dir
            / (
                f"{file_path.stem}_"
                f"{uuid4().hex[:8]}"
                f"{file_path.suffix}"
            )
        )