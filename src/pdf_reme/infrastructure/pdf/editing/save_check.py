"""Yayından önce kaydedilen belgenin bütününün denetimi.

Düzenlenen sayfaların `/Contents` ve `/Resources` girdileri dışında her şey
kaynakla aynı olmalıdır; o ikisi de son denetimden geçen tek sayfalık
kopyayla aynı görünmeli ve eski kaynakların hiçbirini yitirmemelidir.
Kanıtlanamayan her durum rettir."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import pikepdf
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.compression.cancellation import CancellationToken
from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.infrastructure.pdf.document_source import REPAIR_WARNING
from pdf_reme.infrastructure.pdf.editing.document_comparison import (
    GraphComparison,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.pdf_page_renderer import (
    open_document,
    render_page,
    render_size,
    visible_page_size,
)
from pdf_reme.infrastructure.pdf.structure_check import page_frame_difference
from pdf_reme.infrastructure.pdf.syntax_check import has_new_syntax_problems

_RENDER_DPI = 144
# qpdf kayıtta bunları kendisi yazar: xref ve dosya kimliği.
_TRAILER_KEYS = frozenset(
    {
        "/DecodeParms",
        "/Encrypt",
        "/Filter",
        "/ID",
        "/Index",
        "/Length",
        "/Prev",
        "/Size",
        "/Type",
        "/W",
        "/XRefStm",
    }
)
_REWRITTEN_ROOT_KEYS = frozenset({"/Extensions"})
_PAGE_CONTENT_KEYS = frozenset({"/Contents", "/Resources"})
_READ_ERRORS = (*PDF_OBJECT_ERRORS, pikepdf.QpdfRuntimeError, KeyError)


@dataclass(frozen=True, slots=True)
class VerifiedPage:
    # Sayfanın denetimden geçen son halinin `extract_page` kopyası.
    extract: Path


def _never_cancelled() -> None:
    """İptal istenemeyen denetim."""


def check_saved_output(
    source: Path,
    output: Path,
    edited: Mapping[int, VerifiedPage],
    *,
    check_cancelled: Callable[[], None] = _never_cancelled,
) -> None:
    """`edited`: sayfa sırasından o sayfanın doğrulanmış haline. Çıktı
    yayınlanamayacaksa EditRefusedError verir. İptal, `check_cancelled`
    işlevinin kendi hatasıyla yükselir; türü PDF hatalarından olmamalıdır."""
    check_cancelled()

    if not output.is_file():
        _refuse(EditRefusalReason.INVALID_OUTPUT)

    try:
        _check_readable(source, output, check_cancelled)

        with pikepdf.open(source) as old, pikepdf.open(output) as new:
            _check_structure(old, new, edited, check_cancelled)
            _check_edited_pages(new, output, edited, check_cancelled)
    except (*_READ_ERRORS, CompressionError) as error:
        raise EditRefusedError(EditRefusalReason.INVALID_OUTPUT) from error


class _Cancellation(CancellationToken):
    """V1 sözdizimi denetimine iptal işlevini verir."""

    def __init__(self, check_cancelled: Callable[[], None]) -> None:
        super().__init__()
        self.raise_if_cancelled = check_cancelled


def _refuse(reason: EditRefusalReason) -> None:
    raise EditRefusedError(reason)


def _check_readable(
    source: Path, output: Path, check_cancelled: Callable[[], None]
) -> None:
    """İki okuyucu da onarmadan açabiliyor ve kayıt yeni bir sözdizimi
    sorunu getirmemiş."""
    with pikepdf.open(output, attempt_recovery=False) as pdf:
        if pdf.is_encrypted:
            _refuse(EditRefusalReason.INVALID_OUTPUT)

        page_count = len(pdf.pages)

        if any(REPAIR_WARNING in str(item) for item in pdf.get_warnings()):
            _refuse(EditRefusalReason.INVALID_OUTPUT)

    with open_document(output) as document:
        if document.pageCount() != page_count:
            _refuse(EditRefusalReason.INVALID_OUTPUT)

    check_cancelled()

    if has_new_syntax_problems(source, output, _Cancellation(check_cancelled)):
        _refuse(EditRefusalReason.INVALID_OUTPUT)


def _check_structure(
    old: pikepdf.Pdf,
    new: pikepdf.Pdf,
    edited: Mapping[int, VerifiedPage],
    check_cancelled: Callable[[], None],
) -> None:
    """Belgenin düzenlenen sayfa içeriği dışındaki her nesnesi."""
    pages = [page.obj for page in old.pages]
    changed = [page.obj for page in new.pages]

    if len(pages) != len(changed) or not all(
        0 <= index < len(pages) for index in edited
    ):
        _refuse(EditRefusalReason.DOCUMENT_CHANGED)

    for page, other in zip(old.pages, new.pages, strict=True):
        check_cancelled()

        if page_frame_difference(page, other):
            _refuse(EditRefusalReason.DOCUMENT_CHANGED)

    comparison = GraphComparison(check_cancelled)

    # Sayfalar sırasıyla eşlenir: bağlantılar ve /P aynı sıradaki sayfayı
    # göstermelidir.
    if not comparison.pair(old.Root, new.Root) or not all(
        map(comparison.pair, pages, changed)
    ):
        _refuse(EditRefusalReason.DOCUMENT_CHANGED)

    if not comparison.same_entries(
        old.Root, new.Root, _REWRITTEN_ROOT_KEYS
    ) or not comparison.same_entries(old.trailer, new.trailer, _TRAILER_KEYS):
        _refuse(EditRefusalReason.DOCUMENT_CHANGED)

    for index, (page, other) in enumerate(zip(pages, changed, strict=True)):
        ignored = _PAGE_CONTENT_KEYS if index in edited else frozenset()

        if not comparison.same_entries(page, other, ignored):
            _refuse(EditRefusalReason.UNSELECTED_CONTENT_CHANGED)

    # Öbür nesnelerin eşleşmesi bilindikten sonra: eski kaynak kopyayla
    # değiştirilemez.
    for index in edited:
        if not comparison.keeps_resources(
            pages[index].get("/Resources"), changed[index].get("/Resources")
        ):
            _refuse(EditRefusalReason.UNSELECTED_CONTENT_CHANGED)


def _check_edited_pages(
    new: pikepdf.Pdf,
    output: Path,
    edited: Mapping[int, VerifiedPage],
    check_cancelled: Callable[[], None],
) -> None:
    if not edited:
        return

    with open_document(output) as drawn:
        for index, verified in sorted(edited.items()):
            check_cancelled()

            with (
                pikepdf.open(verified.extract) as extract,
                open_document(verified.extract) as expected,
            ):
                if len(extract.pages) != 1:
                    _refuse(EditRefusalReason.INVALID_OUTPUT)

                _check_appearance(
                    expected, drawn, new.pages[index], index, check_cancelled
                )
                _check_content(extract, new, index, check_cancelled)


def _check_appearance(
    expected: QPdfDocument,
    drawn: QPdfDocument,
    page: pikepdf.Page,
    index: int,
    check_cancelled: Callable[[], None],
) -> None:
    if expected.getAllText(0).text() != drawn.getAllText(index).text():
        _refuse(EditRefusalReason.TEXT_MISMATCH)

    size = render_size(*visible_page_size(page), _RENDER_DPI)

    verified = render_page(expected, 0, size)
    # Büyük sayfada tek çizim saniyeler sürebilir.
    check_cancelled()

    if verified != render_page(drawn, index, size):
        _refuse(EditRefusalReason.UNSELECTED_CONTENT_CHANGED)


def _check_content(
    extract: pikepdf.Pdf,
    new: pikepdf.Pdf,
    index: int,
    check_cancelled: Callable[[], None],
) -> None:
    """Çıktıdaki sayfa, doğrulanan kopyadakiyle aynı komutları ve kaynakları
    taşıyor; katmanlar da aynı nesneleri gösteriyor."""
    verified, page = extract.pages[0], new.pages[index]

    if page_frame_difference(verified, page):
        _refuse(EditRefusalReason.DOCUMENT_CHANGED)

    comparison = GraphComparison(check_cancelled)
    pairs = [
        (verified.obj.get(key), page.obj.get(key))
        for key in ("/Contents", "/Resources")
    ]
    pairs.append(
        (extract.Root.get("/OCProperties"), new.Root.get("/OCProperties"))
    )

    if not all(comparison.same(*pair) for pair in pairs):
        _refuse(EditRefusalReason.UNSELECTED_CONTENT_CHANGED)
