"""Kaynaktan yayınlanmış çıktıya kadar tarama iyileştirme akışı."""

import logging
import time
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import pikepdf

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.enhancement.errors import (
    EnhancementError,
    EnhancementErrorReason,
)
from pdf_reme.application.enhancement.options import (
    DeskewMode,
    ScanEnhancementOptions,
)
from pdf_reme.application.enhancement.progress import (
    EnhancementProgress,
    EnhancementStage,
)
from pdf_reme.application.enhancement.result import (
    EnhancementOutcome,
    PageResult,
    PageTreatment,
    SkipReason,
)
from pdf_reme.infrastructure.pdf.enhancement.output_check import (
    check_output,
)
from pdf_reme.infrastructure.pdf.enhancement.page_annotations import (
    separate_annotations,
)
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import PageSkipped
from pdf_reme.infrastructure.pdf.enhancement.page_enhancer import (
    EnhancedPage,
    enhance_page,
    prepare_page,
)
from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.pdf_source import (
    check_source_file,
    ensure_source_unchanged,
    open_compressible_source,
    source_fingerprint,
)

logger = logging.getLogger(__name__)

# Tek bir sayfanın hatası belgeyi durdurmaz; sayfa olduğu gibi kalır.
PAGE_ERRORS = (
    *PDF_OBJECT_ERRORS,
    ArithmeticError,
    LookupError,
    MemoryError,
    cv2.error,
)
# Yazılmayı bekleyen görüntüler bunu aşınca belge diske alınır.
_MAX_PENDING_BYTES = 128 * 1024 * 1024
# İlerlemede aşamaların bittiği noktalar.
_PAGES_END = 0.82
_SAVING_END = 0.86
_VALIDATING_END = 0.98


def skip_reason(error: Exception) -> SkipReason:
    if isinstance(error, PageSkipped):
        return error.reason

    logger.warning("Sayfa iyileştirilemedi: %s", type(error).__name__)

    return (
        SkipReason.TOO_LARGE
        if isinstance(error, MemoryError)
        else SkipReason.UNREADABLE
    )


class PdfEnhancementPipeline:
    def __init__(self) -> None:
        self._publisher = OutputPublisher()

    def enhance(
        self,
        source_path: str | Path,
        output_path: str | Path,
        options: ScanEnhancementOptions,
        progress: EnhancementProgress | None = None,
        cancellation: CancellationToken | None = None,
    ) -> EnhancementOutcome:
        """İptal, yayın başlayana kadar CompressionCancelled yükseltir ve
        çıktı bırakmaz. Kaynak dosya yalnızca okunur."""
        started = time.perf_counter()
        source, output = Path(source_path), Path(output_path)
        token = cancellation or CancellationToken()
        report = progress or (lambda stage, ratio, page: None)
        self._validate_paths(source, output)
        token.raise_if_cancelled()
        fingerprint = source_fingerprint(source)

        with TemporaryDirectory(
            prefix="pdf-reme-",
            ignore_cleanup_errors=True,
        ) as directory:
            candidate = Path(directory) / "enhanced.pdf"
            page_count, results, enhanced = self._write(
                source, candidate, options, report, token
            )
            ensure_source_unchanged(source, fingerprint)
            report(EnhancementStage.VALIDATING, _SAVING_END, 0)
            check_output(
                source,
                candidate,
                enhanced,
                token,
                lambda ratio: report(
                    EnhancementStage.VALIDATING,
                    _SAVING_END + (_VALIDATING_END - _SAVING_END) * ratio,
                    0,
                ),
            )
            ensure_source_unchanged(source, fingerprint)
            output_size = candidate.stat().st_size
            report(EnhancementStage.PUBLISHING, _VALIDATING_END, 0)
            # Son iptal noktası: yayın ya tamamlanır ya hiç başlamaz.
            token.raise_if_cancelled()
            self._publisher.publish(candidate, output)

        return EnhancementOutcome(
            source_path=source,
            output_path=output,
            profile=options.profile,
            page_count=page_count,
            pages=tuple(results),
            original_size_bytes=fingerprint[0],
            output_size_bytes=output_size,
            elapsed_seconds=time.perf_counter() - started,
        )

    def _validate_paths(self, source: Path, output: Path) -> None:
        check_source_file(source)

        if output.suffix.lower() != ".pdf":
            raise ValueError("Çıktı dosyası PDF olmalıdır.")

        self._publisher.ensure_absent(output)

    def _write(
        self,
        source: Path,
        candidate: Path,
        options: ScanEnhancementOptions,
        report: EnhancementProgress,
        token: CancellationToken,
    ) -> tuple[int, list[PageResult], dict[int, EnhancedPage]]:
        """Sayfaları tek tek işler: bellekte aynı anda bir sayfanın
        pikselleri ve sınırlı miktarda kodlanmış görüntü bulunur."""
        results: list[PageResult] = []
        enhanced: dict[int, EnhancedPage] = {}
        pending_bytes = 0
        partial: Path | None = None
        pdf = open_compressible_source(source)

        try:
            page_count = len(pdf.pages)

            if options.deskew != DeskewMode.OFF:
                _separate_annotations(pdf)

            selected = [
                index
                for index in range(page_count)
                if options.includes(index + 1)
            ]

            for position, index in enumerate(selected):
                token.raise_if_cancelled()
                report(
                    EnhancementStage.ENHANCING,
                    _PAGES_END * position / len(selected),
                    index + 1,
                )

                try:
                    page = pdf.pages[index]
                    prepared = prepare_page(
                        pdf, page, options.allow_page_raster
                    )
                    token.raise_if_cancelled()
                    done = enhance_page(
                        pdf, page, index + 1, prepared, options
                    )
                except (PageSkipped, *PAGE_ERRORS) as error:
                    results.append(
                        PageResult(
                            index + 1,
                            PageTreatment.SKIPPED,
                            skip_reason(error),
                        )
                    )
                    continue
                finally:
                    # Sonraki sayfa çizilirken öncekinin pikselleri durmasın.
                    prepared = None

                enhanced[index] = done
                results.append(done.result)
                pending_bytes += done.size_bytes

                if pending_bytes > _MAX_PENDING_BYTES:
                    pdf, partial = _flush(pdf, partial, candidate, index)
                    pending_bytes = 0

            if not enhanced:
                raise EnhancementError(
                    EnhancementErrorReason.NOTHING_TO_ENHANCE,
                    "Seçilen sayfalarda iyileştirilebilecek tarama yok.",
                )

            token.raise_if_cancelled()
            report(EnhancementStage.SAVING, _PAGES_END, 0)
            pdf.save(candidate, fix_metadata_version=False)
        finally:
            pdf.close()

        if partial is not None:
            _discard(partial)

        return page_count, results, enhanced


def _separate_annotations(pdf: pikepdf.Pdf) -> None:
    seen: set[tuple[int, int]] = set()

    for page in pdf.pages:
        # Bozuk bağlantı listesi belgeyi durdurmaz.
        with suppress(*PAGE_ERRORS):
            separate_annotations(pdf, page, seen)


def _flush(
    pdf: pikepdf.Pdf,
    previous: Path | None,
    candidate: Path,
    index: int,
) -> tuple[pikepdf.Pdf, Path]:
    partial = candidate.with_name(f"partial-{index}.pdf")
    pdf.save(partial, fix_metadata_version=False)
    pdf.close()

    if previous is not None:
        _discard(previous)

    return pikepdf.open(partial), partial


def _discard(partial: Path) -> None:
    # Kilitli kalırsa geçici klasörle birlikte silinir.
    with suppress(OSError):
        partial.unlink()
