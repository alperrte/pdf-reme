"""Yayından önce kaydedilen belgenin bütününün denetimi.

Yalnızca metin değiştiyse (`check_saved_output`), düzenlenen sayfaların
`/Contents` ve `/Resources` girdileri dışında her şey kaynakla aynı olmalıdır;
o ikisi de son denetimden geçen tek sayfalık kopyayla aynı görünmeli ve eski
kaynakların hiçbirini yitirmemelidir. Sayfa işlemiyle yeniden kurulan belge
(`check_assembled_output`) oturumdaki sayfalarla, sırasıyla karşılaştırılır.
Kanıtlanamayan her durum rettir."""

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import pikepdf
from pikepdf import Array, Dictionary, Name, Object, Stream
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
from pdf_reme.infrastructure.pdf.editing.page_comparison import page_streams
from pdf_reme.infrastructure.pdf.editing.unused_objects import unused_objects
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
# PDF'in izin verdiği en büyük sayfa (14400 pt) bu çözünürlükte karşılaştırılır;
# sayfa denetimi de aynı sayfayı bu ayrıntıda görür.
_MIN_RENDER_DPI = 20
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
# Sayfanın çıktıya kopyalanan, veri taşıyan girdileri.
_PAGE_DATA_KEYS = ("/Contents", "/Resources", "/Annots")
_ANNOTATION_KEYS = ("/Subtype", "/AS", "/AP")
_READ_ERRORS = (*PDF_OBJECT_ERRORS, pikepdf.QpdfRuntimeError, KeyError)


@dataclass(frozen=True, slots=True)
class VerifiedPage:
    # Sayfanın denetimden geçen son halinin `extract_page` kopyası.
    extract: Path


@dataclass(frozen=True, slots=True)
class SessionPageCheck:
    """Yeniden kurulan belgede sırası gelen sayfanın olması gereken hali."""

    page: pikepdf.Page
    # Sayfanın nesnelerinin sahibi; nesne eşleşmesi belge başınadır.
    owner: object
    # Yalnızca içeriği değişmiş sayfada.
    verified: VerifiedPage | None = None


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


def check_assembled_output(
    sources: Sequence[Path],
    output: Path,
    pages: Sequence[SessionPageCheck],
    removed_contents: Sequence[Object],
    *,
    pages_may_repeat: bool,
    check_cancelled: Callable[[], None] = _never_cancelled,
) -> None:
    """`sources`: sayfa veren belgeler, ilki açılan belgedir.
    `removed_contents`: çıkarılan sayfaların içerikleri. İptal ve ret
    `check_saved_output` gibidir."""
    check_cancelled()

    if not output.is_file():
        _refuse(EditRefusalReason.INVALID_OUTPUT)

    try:
        _check_readable(
            sources[0],
            output,
            check_cancelled,
            added_sources=sources[1:],
            pages_may_repeat=pages_may_repeat,
        )

        with pikepdf.open(output) as new:
            _check_pages(new, pages, check_cancelled)
            _check_removed(new, pages, removed_contents, check_cancelled)
            _check_changed_appearance(new, output, pages, check_cancelled)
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
    source: Path,
    output: Path,
    check_cancelled: Callable[[], None],
    *,
    added_sources: Sequence[Path] = (),
    pages_may_repeat: bool = False,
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

    if has_new_syntax_problems(
        source,
        output,
        _Cancellation(check_cancelled),
        added_sources=added_sources,
        pages_may_repeat=pages_may_repeat,
    ):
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
            pages[index].get("/Resources"),
            changed[index].get("/Resources"),
            unused_objects(
                pages[index].get("/Resources"),
                page_streams(changed[index]),
                pages[index].get("/Annots"),
                check_cancelled,
            ),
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

    size = render_size(
        *visible_page_size(page),
        _RENDER_DPI,
        min_dpi=_MIN_RENDER_DPI,
    )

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


def _check_pages(
    new: pikepdf.Pdf,
    pages: Sequence[SessionPageCheck],
    check_cancelled: Callable[[], None],
) -> None:
    """Sayfa sayısı, sırası, çerçevesi, içeriği, kaynakları ve annotation'ları
    oturumdakiyle aynı."""
    if len(new.pages) != len(pages):
        _refuse(EditRefusalReason.DOCUMENT_CHANGED)

    comparisons: dict[object, GraphComparison] = {}

    for expected, page in zip(pages, new.pages, strict=True):
        check_cancelled()

        if page_frame_difference(expected.page, page):
            _refuse(EditRefusalReason.DOCUMENT_CHANGED)

        comparison = comparisons.setdefault(
            expected.owner, GraphComparison(check_cancelled)
        )

        if not all(
            comparison.same(expected.page.obj.get(key), page.obj.get(key))
            for key in _PAGE_CONTENT_KEYS
        ):
            _refuse(EditRefusalReason.UNSELECTED_CONTENT_CHANGED)

        _check_annotations(expected.page, page, check_cancelled)


def _check_annotations(
    expected: pikepdf.Page,
    page: pikepdf.Page,
    check_cancelled: Callable[[], None],
) -> None:
    """Bağlantı hedefi ve alan bağı yeni belgede yeniden kurulur; türü, yeri
    ve görünümü aynı kalmalıdır."""
    for old, new in zip(
        expected.obj.get("/Annots", []),
        page.obj.get("/Annots", []),
        strict=True,
    ):
        if not isinstance(old, Dictionary) or not isinstance(new, Dictionary):
            continue

        if _numbers(old.get("/Rect")) != _numbers(new.get("/Rect")) or not all(
            GraphComparison(check_cancelled).same(old.get(key), new.get(key))
            for key in _ANNOTATION_KEYS
        ):
            _refuse(EditRefusalReason.UNSELECTED_CONTENT_CHANGED)


def _numbers(box: Object | None) -> list[float]:
    return [] if box is None else [round(float(value), 3) for value in box]


def _check_removed(
    new: pikepdf.Pdf,
    pages: Sequence[SessionPageCheck],
    removed_contents: Sequence[Object],
    check_cancelled: Callable[[], None],
) -> None:
    """Sayfa ağacı dışında sayfa nesnesi yok; çıkarılan sayfaların içeriği,
    kalan sayfalarda da bulunmuyorsa, dosyanın hiçbir akışında yok."""
    kept = {page.obj.objgen for page in new.pages}

    for item in new.objects:
        if (
            isinstance(item, Dictionary)
            and item.get("/Type") == Name.Page
            and item.objgen not in kept
        ):
            _refuse(EditRefusalReason.DOCUMENT_CHANGED)

    forbidden = _digests(
        stream
        for contents in removed_contents
        for stream in _reachable_streams([contents], set())
    )
    seen: dict[object, set] = {}

    for expected in pages:
        if not forbidden:
            return

        check_cancelled()
        forbidden -= _digests(
            _reachable_streams(
                [expected.page.obj.get(key) for key in _PAGE_DATA_KEYS],
                seen.setdefault(expected.owner, set()),
            )
        )

    for item in new.objects:
        check_cancelled()

        if isinstance(item, Stream) and _digests([item]) & forbidden:
            _refuse(EditRefusalReason.DOCUMENT_CHANGED)


def _reachable_streams(
    values: Iterable[object], seen: set[tuple[int, int]]
) -> Iterator[Stream]:
    """Değerlerden ulaşılan akışlar; başka sayfalara geçilmez."""
    pending = list(values)

    while pending:
        value = pending.pop()

        if not isinstance(value, Object):
            continue

        if value.is_indirect:
            if value.objgen in seen:
                continue

            seen.add(value.objgen)

        if isinstance(value, Array):
            pending.extend(value)
            continue

        if isinstance(value, Stream):
            yield value
        elif not isinstance(value, Dictionary) or (
            value.get("/Type") == Name.Page
        ):
            continue

        pending.extend(
            item for key, item in value.items() if key != "/Parent"
        )


def _digests(streams: Iterable[Stream]) -> set[bytes]:
    """Boş olmayan, görsel dışı akışların açık verilerinin özetleri."""
    digests = set()

    for stream in streams:
        if stream.get("/Subtype") == Name.Image:
            continue

        try:
            data = stream.read_bytes()
        except pikepdf.PdfError:
            # Çözülemeyen süzgeç: veri kayıtta da aynen taşınır.
            data = stream.read_raw_bytes()

        if data:
            digests.add(sha256(data).digest())

    return digests


def _check_changed_appearance(
    new: pikepdf.Pdf,
    output: Path,
    pages: Sequence[SessionPageCheck],
    check_cancelled: Callable[[], None],
) -> None:
    """İçeriği değişen sayfalar, doğrulanan kopyayla aynı metni ve görüntüyü
    veriyor."""
    with open_document(output) as drawn:
        for index, expected in enumerate(pages):
            if expected.verified is None:
                continue

            check_cancelled()

            with open_document(expected.verified.extract) as verified:
                _check_appearance(
                    verified, drawn, new.pages[index], index, check_cancelled
                )
