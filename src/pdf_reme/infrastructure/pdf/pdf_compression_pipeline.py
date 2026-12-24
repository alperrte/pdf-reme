"""Kaynaktan yayınlanmış çıktıya kadar sıkıştırma akışı."""

import logging
import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import pikepdf

from pdf_reme.application.compression.engine_result import (
    StructureCompressionResult,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.application.compression.options import (
    PdfCompressionOptions,
)
from pdf_reme.application.compression.planner import (
    AdaptiveCompressionPlanner,
)
from pdf_reme.application.compression.result import (
    CompressionOutcome,
)
from pdf_reme.application.compression.selection import (
    CompressionCandidate,
    OriginalPreservedReason,
    is_within_target,
    select_candidate,
)
from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher
from pdf_reme.infrastructure.pdf.pdf_analysis_service import (
    PdfAnalysisService,
)
from pdf_reme.infrastructure.pdf.pdf_source import (
    check_source_file,
    open_compressible_source,
    source_rejected,
)
from pdf_reme.infrastructure.pdf.pdf_structure_compression_engine import (
    PdfStructureCompressionEngine,
)

logger = logging.getLogger(__name__)


class PdfCompressionPipeline:
    """Kaynağı sıkıştırır; kazanç yoksa orijinali aynen yayınlar."""

    def __init__(self) -> None:
        self._analysis_service = PdfAnalysisService()
        self._planner = AdaptiveCompressionPlanner()
        self._engine = PdfStructureCompressionEngine()
        self._publisher = OutputPublisher()

    def compress(
        self,
        source_path: str | Path,
        output_path: str | Path,
        options: PdfCompressionOptions,
    ) -> CompressionOutcome:
        started = time.perf_counter()
        source = Path(source_path)
        output = Path(output_path)

        self._validate_paths(source, output)

        fingerprint = self._fingerprint(source)
        original_size = fingerprint[0]

        # Koruma denetimi: hiçbir yol bu adımı atlayarak yayınlayamaz.
        with open_compressible_source(source) as pdf:
            page_count = len(pdf.pages)

        # Kilitli kalan bir geçici dosya, biten işi hataya çevirmesin.
        with TemporaryDirectory(
            prefix="pdf-reme-",
            ignore_cleanup_errors=True,
        ) as directory:
            workspace = Path(directory)
            result = selected = preserved_reason = None
            attempt_count = 0

            if is_within_target(original_size, options.target_size_bytes):
                preserved_reason = (
                    OriginalPreservedReason.ALREADY_WITHIN_TARGET
                )
            else:
                attempt_count = 1
                result = self._create_structure_candidate(
                    source,
                    workspace / "structure.pdf",
                    options,
                )
                candidates = (
                    []
                    if result is None
                    else [
                        CompressionCandidate(
                            result.output_path,
                            result.output_size_bytes,
                        )
                    ]
                )
                selected = select_candidate(
                    original_size,
                    candidates,
                    options.target_size_bytes,
                )

                if selected is None:
                    preserved_reason = (
                        OriginalPreservedReason.NO_SIGNIFICANT_GAIN
                        if candidates
                        else OriginalPreservedReason.NO_VALID_CANDIDATE
                    )

            self._ensure_unchanged(source, fingerprint)

            if selected is None:
                # Kaynak değil, denetlenmiş kopyası yayınlanır: sonradan
                # değişen kaynak çıktıya yansımaz.
                chosen = workspace / "original.pdf"
                shutil.copyfile(source, chosen)
                self._ensure_unchanged(source, fingerprint)
                output_size = original_size
            else:
                chosen = selected.path
                output_size = selected.size_bytes

            self._publisher.publish(chosen, output)

        return CompressionOutcome(
            source_path=source,
            output_path=output,
            original_size_bytes=original_size,
            output_size_bytes=output_size,
            page_count=page_count,
            profile=options.profile,
            target_size_bytes=options.target_size_bytes,
            attempt_count=attempt_count,
            original_preserved_reason=preserved_reason,
            rasterized=selected is not None and selected.rasterized,
            changed_image_count=(
                0 if selected is None else result.changed_image_count
            ),
            skipped_image_count=(
                0 if result is None else result.skipped_image_count
            ),
            unsupported_image_count=(
                0 if result is None else result.unsupported_image_count
            ),
            elapsed_seconds=time.perf_counter() - started,
        )

    def _validate_paths(
        self,
        source: Path,
        output: Path,
    ) -> None:
        check_source_file(source)

        if output.suffix.lower() != ".pdf":
            raise ValueError("Çıktı dosyası PDF olmalıdır.")

        # samefile, sembolik ve hard link'leri de yakalar.
        if output.exists() and output.samefile(source):
            raise ValueError("Kaynak PDF üzerine doğrudan yazılamaz.")

        self._publisher.ensure_absent(output)

    def _create_structure_candidate(
        self,
        source: Path,
        candidate: Path,
        options: PdfCompressionOptions,
    ) -> StructureCompressionResult | None:
        """Aday doğrulamadan geçmezse None döner."""
        try:
            plan = self._planner.create_plan(
                self._analysis_service.analyze(source),
                options,
            )
            return self._engine.apply(source, candidate, plan)
        except pikepdf.PdfError as error:
            raise source_rejected(
                CompressionErrorReason.SOURCE_CORRUPT
            ) from error
        except CompressionError as error:
            if error.reason != CompressionErrorReason.OUTPUT_INVALID:
                raise

            logger.warning("Sıkıştırma adayı reddedildi: %s", error)
            return None

    def _fingerprint(
        self,
        source: Path,
    ) -> tuple[int, int]:
        status = source.stat()

        return status.st_size, status.st_mtime_ns

    def _ensure_unchanged(
        self,
        source: Path,
        fingerprint: tuple[int, int],
    ) -> None:
        try:
            unchanged = self._fingerprint(source) == fingerprint
        except FileNotFoundError:
            unchanged = False

        if not unchanged:
            raise CompressionError(
                CompressionErrorReason.SOURCE_CHANGED,
                "Kaynak PDF işlem sırasında değişti. Yeniden deneyin.",
            )
