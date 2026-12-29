"""İyileştirilmiş PDF'in yayınlanmadan önce kaynakla karşılaştırılması."""

import logging
from collections.abc import Callable, Mapping
from pathlib import Path

import cv2
import numpy as np
import pikepdf

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.errors import SourceRejectedError
from pdf_reme.application.enhancement.errors import (
    EnhancementError,
    EnhancementErrorReason,
)
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import (
    PageSkipped,
    largest_difference,
    render_page,
)
from pdf_reme.infrastructure.pdf.enhancement.page_content import (
    MarkKind,
    read_marks,
)
from pdf_reme.infrastructure.pdf.enhancement.page_enhancer import (
    EnhancedPage,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document
from pdf_reme.infrastructure.pdf.structure_check import (
    document_difference,
    has_same_images,
    page_frame_difference,
    page_streams,
)
from pdf_reme.infrastructure.pdf.syntax_check import (
    has_new_syntax_problems,
)

logger = logging.getLogger(__name__)

# Sayfa, küçük kopyanın bu katı büyüklükte çizilip küçültülür.
_RENDER_FACTOR = 4
# Karşılaştırılan karelerin kenarı ve izin verilen parlaklık farkı.
_BLOCK = 4
_MAX_BLOCK_DIFFERENCE = 24
# İlerlemede sayfa karşılaştırmasının bittiği yer; kalanı sözdizimi
# denetimidir.
_PAGES_END = 0.9


def check_output(
    source: Path,
    candidate: Path,
    enhanced: Mapping[int, EnhancedPage],
    cancellation: CancellationToken,
    progress: Callable[[float], None],
) -> None:
    """`enhanced`: sayfa sırası → yapılan iş. Listede olmayan sayfa
    değişmişse, olan sayfa beklenenden farklı görünüyorsa veya metin,
    bağlantı, yer imi kaybolmuşsa EnhancementError, kaynaktaki görsel
    hasarlıysa SourceRejectedError yükseltir."""
    try:
        with (
            pikepdf.open(source) as original,
            pikepdf.open(candidate) as output,
            open_document(candidate) as document,
        ):
            _require_same(document_difference(original, output))
            count = len(output.pages)

            for index, (page, changed) in enumerate(
                zip(original.pages, output.pages)
            ):
                cancellation.raise_if_cancelled()
                progress(_PAGES_END * index / count)
                done = enhanced.get(index)
                _require_same(
                    page_frame_difference(
                        page,
                        changed,
                        is_cropped=done is not None and done.result.cropped,
                    )
                )

                if done is None:
                    _require(
                        page_streams(page) == page_streams(changed)
                        and has_same_images(page, changed),
                        "seçilmeyen sayfa",
                    )
                    continue

                _require(
                    _texts(original, page) == _texts(output, changed),
                    "metin",
                )

                if done.thumbnail is not None:
                    _check_appearance(document, index, done.thumbnail)

        _require(
            not has_new_syntax_problems(
                source,
                candidate,
                cancellation,
                lambda ratio: progress(_PAGES_END + (1 - _PAGES_END) * ratio),
            ),
            "sözdizimi",
        )
    except SourceRejectedError:
        raise
    except (*PDF_OBJECT_ERRORS, LookupError, PageSkipped) as error:
        raise _invalid("okunamıyor") from error


def _check_appearance(document, index: int, expected: np.ndarray) -> None:
    height, width = expected.shape
    drawn = render_page(
        document, index, (width * _RENDER_FACTOR, height * _RENDER_FACTOR)
    )
    shown = cv2.resize(
        cv2.cvtColor(drawn, cv2.COLOR_RGB2GRAY),
        (width, height),
        interpolation=cv2.INTER_AREA,
    )
    _require(
        largest_difference(shown, expected, _BLOCK) <= _MAX_BLOCK_DIFFERENCE,
        "görüntü",
    )


def _texts(pdf: pikepdf.Pdf, page: pikepdf.Page) -> list[bytes]:
    return [
        mark.text
        for mark in read_marks(pdf, page)
        if mark.kind == MarkKind.TEXT and not mark.is_drawn_text
    ]


def _require_same(difference: str | None) -> None:
    if difference is not None:
        raise _invalid(difference)


def _require(condition: bool, subject: str) -> None:
    if not condition:
        raise _invalid(subject)


def _invalid(subject: str) -> EnhancementError:
    logger.error("İyileştirme çıktısı doğrulanamadı: %s", subject)

    return EnhancementError(
        EnhancementErrorReason.OUTPUT_INVALID,
        "İyileştirilmiş PDF doğrulanamadı; çıktı oluşturulmadı.",
    )
