"""Numaralanmış PDF'in yayınlanmadan önce kaynakla karşılaştırılması."""

import hashlib
import logging
import re
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import pikepdf
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.bates.errors import (
    BatesError,
    BatesErrorReason,
)
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.infrastructure.pdf.bates.stamp import StampedPage
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.pdf_output_validator import (
    has_new_syntax_problems,
)
from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document
from pdf_reme.infrastructure.pdf.structure_check import (
    document_difference,
    page_frame_difference,
    page_images,
    page_streams,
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
# İlerlemede sayfa karşılaştırmasının ve hızlı denetimin bittiği yer; kalanı
# yalnızca sorunlu belgelerde gereken tam sözdizimi denetimidir.
_PAGES_END = 0.9
_QUICK_CHECK_END = 0.95
# Kayıtta nesne numaraları değişir.
_REFERENCE = re.compile(rb"\d+ \d+ R")


def check_output(
    source: Path,
    candidate: Path,
    stamped: Mapping[int, StampedPage],
    cancellation: CancellationToken,
    progress: Callable[[float], None],
) -> None:
    """`stamped`: sayfa sırası → yazılan numara. Numara dışında bir şey
    değiştiyse veya numara yerinde okunamıyorsa BatesError yükseltir."""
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

            if _is_clean(original, output, cancellation, progress):
                return

        # Okunan uyarı bir daha verilmez; tam denetim belgeleri yeniden açar.
        with (
            pikepdf.open(source) as original,
            pikepdf.open(candidate) as output,
        ):
            if has_new_syntax_problems(
                original,
                output,
                source,
                candidate,
                cancellation,
                lambda ratio: progress(
                    _QUICK_CHECK_END + (1 - _QUICK_CHECK_END) * ratio
                ),
            ):
                raise _invalid("sözdizimi")
    except (*PDF_OBJECT_ERRORS, CompressionError) as error:
        raise _invalid("okunamıyor") from error


class _DiscardingParser(pikepdf.StreamParser):
    def handle_object(self, *_args) -> None:
        pass

    def handle_eof(self) -> None:
        pass


def _is_clean(
    original: pikepdf.Pdf,
    output: pikepdf.Pdf,
    cancellation: CancellationToken,
    progress: Callable[[float], None],
) -> bool:
    """Tam sözdizimi denetimi bütün görselleri çözer ve bu sırada arayüzü
    bekletir. Kaynaktakiyle aynı olan veri yeni sorun doğurmaz; yalnızca
    değişen veri çözülür. False: karar tam denetime kalır."""
    try:
        known = {key for _, key in _streams(original, cancellation)}

        for stream, key in _streams(output, cancellation):
            if key not in known:
                stream.read_bytes()

        count = len(output.pages)
        share = _QUICK_CHECK_END - _PAGES_END

        for index, page in enumerate(output.pages, start=1):
            cancellation.raise_if_cancelled()
            progress(_PAGES_END + share * index / count)
            page.parse_contents(_DiscardingParser())
    except PDF_OBJECT_ERRORS:
        return False

    return not output.get_warnings()


def _streams(
    pdf: pikepdf.Pdf,
    cancellation: CancellationToken,
) -> Iterator[tuple[pikepdf.Stream, tuple[bytes, bytes]]]:
    """Belgedeki veriler; anahtar, içeriğin ve kodlamasının özetidir."""
    for item in pdf.objects:
        if not isinstance(item, pikepdf.Stream):
            continue

        cancellation.raise_if_cancelled()
        coding = b" ".join(
            value.unparse(resolved=True)
            for value in (item.get("/Filter"), item.get("/DecodeParms"))
            if value is not None
        )

        yield (
            item,
            (
                hashlib.sha256(item.read_raw_bytes()).digest(),
                _REFERENCE.sub(b"R", coding),
            ),
        )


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

    return expected == page_streams(changed) and page_images(
        page
    ) == page_images(changed)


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
