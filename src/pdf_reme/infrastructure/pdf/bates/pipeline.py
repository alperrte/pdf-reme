"""Tek belgenin numaralanması: kaynaktan yayınlanmış çıktıya kadar."""

from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from pdf_reme.application.bates.options import BatesOptions
from pdf_reme.application.bates.plan import DocumentNumbers
from pdf_reme.application.bates.progress import BatesProgress, BatesStage
from pdf_reme.application.bates.result import BatesOutcome
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.infrastructure.pdf.bates.output_check import check_output
from pdf_reme.infrastructure.pdf.bates.page_ink import (
    open_ink_reader,
)
from pdf_reme.infrastructure.pdf.bates.stamp import (
    PageStamper,
    StampedPage,
)
from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.pdf_source import (
    check_source_file,
    ensure_source_unchanged,
    open_compressible_source,
    source_fingerprint,
    source_rejected,
)

# İlerlemede aşamaların bittiği noktalar.
_PAGES_END = 0.1
_SAVING_END = 0.15


class PdfBatesPipeline:
    def __init__(self) -> None:
        self._publisher = OutputPublisher()

    def number(
        self,
        source_path: str | Path,
        output_path: str | Path,
        numbers: DocumentNumbers,
        options: BatesOptions,
        progress: BatesProgress | None = None,
        cancellation: CancellationToken | None = None,
    ) -> BatesOutcome:
        """`numbers` en az bir sayfa içermelidir. İptal, yayın başlayana
        kadar CompressionCancelled yükseltir ve çıktı bırakmaz. Kaynak
        dosya yalnızca okunur."""
        source, output = Path(source_path), Path(output_path)
        token = cancellation or CancellationToken()
        report = progress or (lambda stage, ratio: None)
        check_source_file(source)
        self._publisher.ensure_absent(output)
        token.raise_if_cancelled()
        fingerprint = source_fingerprint(source)

        with TemporaryDirectory(
            prefix="pdf-reme-",
            ignore_cleanup_errors=True,
        ) as directory:
            candidate = Path(directory) / "numbered.pdf"
            stamped = self._write(
                source, candidate, numbers, options, report, token
            )
            ensure_source_unchanged(source, fingerprint)
            check_output(
                source,
                candidate,
                stamped,
                token,
                lambda ratio: report(
                    BatesStage.VALIDATING,
                    _SAVING_END + (1 - _SAVING_END) * ratio,
                ),
            )
            ensure_source_unchanged(source, fingerprint)
            output_size = candidate.stat().st_size
            # Son iptal noktası: yayın ya tamamlanır ya hiç başlamaz.
            token.raise_if_cancelled()
            self._publisher.publish(candidate, output)

        return BatesOutcome(
            source_path=source,
            output_path=output,
            page_count=numbers.page_count,
            numbered_count=len(stamped),
            moved_count=sum(
                page.position != options.style.position
                for page in stamped.values()
            ),
            first_text=options.format.text(numbers.first),
            last_text=options.format.text(numbers.last),
            original_size_bytes=fingerprint[0],
            output_size_bytes=output_size,
        )

    def _write(
        self,
        source: Path,
        candidate: Path,
        numbers: DocumentNumbers,
        options: BatesOptions,
        report: BatesProgress,
        token: CancellationToken,
    ) -> dict[int, StampedPage]:
        """Sayfa sırası → yazılan numara."""
        stamped: dict[int, StampedPage] = {}

        with open_compressible_source(source) as pdf:
            if len(pdf.pages) != numbers.page_count:
                # Numaralar eski sayfa sayısına göre dağıtılmıştı.
                raise CompressionError(
                    CompressionErrorReason.SOURCE_CHANGED,
                    "Kaynak PDF işlem sırasında değişti. Yeniden deneyin.",
                )

            try:
                stamper = PageStamper(pdf, options.style, options.format)

                with (
                    open_ink_reader(source)
                    if options.style.avoid_overlap
                    else nullcontext(lambda page, index: None)
                ) as read_ink:
                    for position, (page_number, number) in enumerate(
                        numbers.values.items()
                    ):
                        token.raise_if_cancelled()
                        report(
                            BatesStage.NUMBERING,
                            _PAGES_END * position / len(numbers.values),
                        )
                        index = page_number - 1
                        page = pdf.pages[index]
                        stamped[index] = stamper.stamp(
                            page,
                            options.format.text(number),
                            read_ink(page, index),
                        )
            except PDF_OBJECT_ERRORS as error:
                raise source_rejected(
                    CompressionErrorReason.SOURCE_CORRUPT
                ) from error

            token.raise_if_cancelled()
            report(BatesStage.SAVING, _PAGES_END)
            pdf.save(candidate, fix_metadata_version=False)

        return stamped
