"""Numaralanacak bütün sayfaların çakışma denetimi."""

import logging
from collections.abc import Iterable, Sequence
from pathlib import Path

from pdf_reme.application.bates.options import BatesOptions, BatesPosition
from pdf_reme.application.bates.overlap import OverlapReport, summarize
from pdf_reme.application.bates.plan import DocumentNumbers
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.infrastructure.pdf.bates.font import load_fonts
from pdf_reme.infrastructure.pdf.bates.page_ink import (
    PageInk,
    open_ink_reader,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.pdf_source import (
    open_compressible_source,
    source_fingerprint,
)

logger = logging.getLogger(__name__)

# Dosya ve sürümü.
_DocumentKey = tuple[Path, tuple]


class PdfOverlapScan:
    """Sayfaların doluluğu saklanır: ayar değiştiğinde sayfalar yeniden
    çizilmez."""

    def __init__(self) -> None:
        self._documents: dict[_DocumentKey, dict[int, PageInk | None]] = {}

    def scan(
        self,
        documents: Sequence[tuple[str | Path, DocumentNumbers]],
        options: BatesOptions,
        cancellation: CancellationToken,
    ) -> OverlapReport:
        """İptal edilse de o ana kadar okunan sayfalar saklanır."""
        fonts = load_fonts(options.style.font, options.style.bold)
        free: list[frozenset[BatesPosition] | None] = []
        known: dict[_DocumentKey, dict[int, PageInk | None]] = {}

        for path, numbers in documents:
            source = Path(path)

            try:
                key = source, source_fingerprint(source)
            except OSError:
                # Nedenini numaralandırma bildirir.
                free += [None] * len(numbers.values)
                continue

            pages = known[key] = self._documents.setdefault(key, {})
            _read_missing(source, numbers.values, pages, cancellation)

            for page_number, number in numbers.values.items():
                cancellation.raise_if_cancelled()
                ink = pages.get(page_number)
                free.append(
                    ink
                    and ink.free_positions(
                        fonts.shape(options.format.text(number)).metrics,
                        options.style,
                    )
                )

        self._documents = known

        return summarize(options.style.position, free)


def _read_missing(
    source: Path,
    page_numbers: Iterable[int],
    pages: dict[int, PageInk | None],
    cancellation: CancellationToken,
) -> None:
    missing = [number for number in page_numbers if number not in pages]

    if not missing:
        return

    try:
        with (
            open_compressible_source(source) as pdf,
            open_ink_reader(source) as read_ink,
        ):
            for number in missing:
                cancellation.raise_if_cancelled()
                pages[number] = (
                    read_ink(pdf.pages[number - 1], number - 1)
                    if number <= len(pdf.pages)
                    else None
                )
    except (CompressionError, OSError, *PDF_OBJECT_ERRORS) as error:
        logger.warning(
            "Belgenin çakışması denetlenemedi: %s", type(error).__name__
        )
