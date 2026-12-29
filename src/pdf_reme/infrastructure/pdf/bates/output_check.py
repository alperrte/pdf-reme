"""Numaralanmış PDF'in yayınlanmadan önce kaynakla karşılaştırılması."""

import logging
import re
import unicodedata
from collections.abc import Callable, Mapping
from pathlib import Path

import pikepdf
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.bates.bidi import embedding_levels
from pdf_reme.application.bates.errors import (
    BatesError,
    BatesErrorReason,
)
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    SourceRejectedError,
)
from pdf_reme.infrastructure.pdf.bates.stamp import StampedPage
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

# Okunan ve hesaplanan yer arasında izin verilen fark (punto).
_TOLERANCE = 2.0
# Okuyucu, metnin yerini tam sayfa birimine yuvarlar.
_ROUNDING = 1.0
# Satır seçilirken kutunun kenarından en çok bu oranda içeri girilir.
_MAX_INSET_RATIO = 0.1
# Numara en son yazılır; sayfanın sonundaki eşleşmeler yeterlidir.
_MAX_MATCHES = 50
# İlerlemede sayfa karşılaştırmasının bittiği yer; kalanı sözdizimi
# denetimidir.
_PAGES_END = 0.9


def check_output(
    source: Path,
    candidate: Path,
    stamped: Mapping[int, StampedPage],
    cancellation: CancellationToken,
    progress: Callable[[float], None],
) -> None:
    """`stamped`: sayfa sırası → yazılan numara. Numara dışında bir şey
    değiştiyse veya numara yerinde okunamıyorsa BatesError, kaynaktaki
    görsel hasarlıysa SourceRejectedError yükseltir."""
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
                _require_same(page_frame_difference(page, changed))
                stamp = stamped.get(index)

                if not _has_same_content(page, changed, stamp):
                    raise _invalid("içerik")

                if stamp is not None and not _shows(
                    document, index, stamp, cancellation
                ):
                    raise _invalid(f"numara, sayfa {index + 1}")

        if has_new_syntax_problems(
            source,
            candidate,
            cancellation,
            lambda ratio: progress(_PAGES_END + (1 - _PAGES_END) * ratio),
        ):
            raise _invalid("sözdizimi")
    except SourceRejectedError:
        raise
    except (*PDF_OBJECT_ERRORS, CompressionError) as error:
        raise _invalid("okunamıyor") from error


def _has_same_content(
    page: pikepdf.Page,
    changed: pikepdf.Page,
    stamp: StampedPage | None,
) -> bool:
    expected = page_streams(page)

    if stamp is not None:
        if stamp.content is not None:
            expected = [stamp.content]

        expected = [stamp.before, *expected, stamp.after]

    return expected == page_streams(changed) and has_same_images(
        page, changed
    )


def _shows(
    document: QPdfDocument,
    index: int,
    stamp: StampedPage,
    cancellation: CancellationToken,
) -> bool:
    page_text = document.getAllText(index)
    text = page_text.text()
    # Satır sonundaki tireyi ve boşluk türünü okuyucu değiştirebilir.
    words = re.sub(r"^\W+|\W+$", "", stamp.text).split()

    if any(level % 2 for level in embedding_levels(stamp.text)):
        # Okuyucu sağdan sola yazıda işaretlerin sırasını değiştirebilir;
        # sayının yerinde olması yeterlidir.
        words = [max(re.findall("[0-9]+", stamp.text), key=len)]

    expected = re.compile(r"\s+".join(map(_word_pattern, words)))
    tolerance = max(_TOLERANCE / stamp.user_unit, _ROUNDING)
    height = document.pagePointSize(index).height()
    area = QRectF(
        QPointF(stamp.left, height - stamp.top),
        QPointF(stamp.right, height - stamp.bottom),
    )
    inset = min(tolerance, area.width() * _MAX_INSET_RATIO)

    if expected.search(
        document.getSelection(
            index,
            QPointF(area.left() + inset, area.center().y()),
            QPointF(area.right() - inset, area.center().y()),
        ).text()
    ):
        return True

    # Numaranın altında sayfanın kendi yazısı var. Metinde görünmeyen
    # karakterler sırayı kaydırır; sayfanın sonundan veya başından sayılır.
    allowed = area.adjusted(-tolerance, -tolerance, tolerance, tolerance)
    matches = list(expected.finditer(text))[-_MAX_MATCHES:]

    for match in reversed(matches):
        for shift in {page_text.endIndex() - len(text), 0}:
            cancellation.raise_if_cancelled()
            found = document.getSelectionAtIndex(
                index, match.start() + shift, match.end() - match.start()
            )
            box = found.boundingRectangle().normalized()

            if (
                expected.search(found.text())
                and allowed.contains(box.topLeft())
                and allowed.contains(box.bottomRight())
            ):
                return True

    return False


def _word_pattern(word: str) -> str:
    """Okuyucu "ﬁ" gibi birleşik harfleri ayırabilir."""
    return "".join(
        f"(?:{re.escape(letter)}|{re.escape(plain)})"
        if (plain := unicodedata.normalize("NFKC", letter)) != letter
        else re.escape(letter)
        for letter in word
    )


def _require_same(difference: str | None) -> None:
    if difference is not None:
        raise _invalid(difference)


def _invalid(subject: str) -> BatesError:
    logger.error("Bates çıktısı doğrulanamadı: %s", subject)

    return BatesError(
        BatesErrorReason.OUTPUT_INVALID,
        "Numaralanmış PDF doğrulanamadı; çıktı oluşturulmadı.",
    )
