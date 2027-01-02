"""Tek bir sayfanın içeriğini domain modeline okur.

Yalnızca istenen sayfa okunur ve belge hiç değiştirilmez. Sonuç pikepdf
nesnesi tutmaz; belge kapandıktan sonra da kullanılabilir."""

import gc
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pikepdf
from pikepdf import Array, Object, Stream

from pdf_reme.domain.document.page_content import (
    ContentIssue,
    ContentIssueKind,
    PageContent,
)
from pdf_reme.domain.document.source import PageReference, SourceReference
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimitError,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.content_interpreter import (
    ContentInterpreter,
)
from pdf_reme.infrastructure.pdf.content.graphics_state import (
    GraphicsState,
    initial_paint,
)
from pdf_reme.infrastructure.pdf.content.page_collector import PageCollector
from pdf_reme.infrastructure.pdf.content.resources import (
    COLOR_SPACES,
    ResourceScope,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.content.stream_decoder import decode_stream
from pdf_reme.infrastructure.pdf.opened_document import OpenedDocument
from pdf_reme.infrastructure.pdf.page_geometry_reader import (
    read_page_geometry,
)

_DEFAULT_LIMITS = ContentLimits()


def _never_cancelled() -> None:
    """İptal istenemeyen okuma."""


def read_page_content(
    document: OpenedDocument,
    reference: PageReference,
    *,
    check_cancelled: Callable[[], None] = _never_cancelled,
    limits: ContentLimits = _DEFAULT_LIMITS,
) -> PageContent:
    """Bozuk içerik hata vermez; `PageContent.issues` içinde bildirilir.
    Sınır aşılırsa yarım liste yerine yalnızca bu sorun döner.

    Güncel olmayan referans StaleReferenceError, değişmiş dosya
    DocumentRefusedError, sayfa kutuları geçersizse DocumentValueError verir.
    İptal, `check_cancelled` işlevinin kendi hatasıyla yükselir. İptal
    istendikten sonra işlev her çağrıda bu hatayı vermelidir; hatanın türü
    PDF_READ_ERRORS içinde olmamalıdır."""
    check_cancelled()
    page = document.page(reference)
    document.ensure_source_unchanged()
    geometry = read_page_geometry(page)

    try:
        budget = ContentBudget(limits, check_cancelled)

        with _without_cycle_collection():
            content = _read(
                page, PageCollector(reference, budget, document.catalog)
            ).content(geometry)
    except ContentLimitError:
        content = PageContent(
            reference,
            geometry,
            issues=(ContentIssue(ContentIssueKind.LIMIT_EXCEEDED, None),),
        )

    check_cancelled()
    # Akışlar dosyadan gerektikçe okunur; dosya bu arada değişmiş olabilir.
    document.ensure_source_unchanged()

    return content


def read_source_bytes(
    document: OpenedDocument, content: PageContent, source: SourceReference
) -> tuple[bytes, ...]:
    """Komutun belgedeki özgün, çözülmüş baytları; geçtiği her akış için bir
    parça. `source`, `content` içindeki bir nesneden alınmalıdır."""
    if source.page != content.page:
        raise ValueError("Komut bu içeriğe ait değil.")

    page = document.page(source.page)
    document.ensure_source_unchanged()
    limit = _DEFAULT_LIMITS.content_bytes

    if source.form_path:
        forms = {form.content_path: form for form in content.forms}
        streams = [document.resource(forms[source.form_path].resource)]
    else:
        streams = _page_streams(page)

    return ContentStreams(
        [
            decode_stream(stream, limit).data
            if isinstance(stream, Stream)
            else b""
            for stream in streams
        ]
    ).pieces(source.span)


@contextmanager
def _without_cycle_collection() -> Iterator[None]:
    """Okunan nesneler döngü kurmaz; sayısını `ContentLimits` sınırlar.

    Döngü toplayıcı, sayı arttıkça hepsini baştan gezer: 200.000 harfli
    sayfada sürenin dörtte biri, iptalin ve arayüzün en uzun beklemesi
    odur."""
    was_enabled = gc.isenabled()
    gc.disable()

    try:
        yield
    finally:
        if was_enabled:
            # Yeni nesneler gezilmeden en yaşlı kuşağa geçer; yoksa toplayıcı
            # açılır açılmaz hepsine bakar.
            gc.freeze()
            gc.unfreeze()
            gc.enable()


def _read(page: pikepdf.Page, collector: PageCollector) -> PageCollector:
    streams = []
    is_damaged = False

    for stream in _page_streams(page):
        # Okunamayan akışın yeri korunur; sonrakilerin sırası kaymaz.
        decoded = (
            collector.decoded(stream) if isinstance(stream, Stream) else None
        )
        is_damaged |= decoded is None or decoded.is_damaged
        streams.append(b"" if decoded is None else decoded.data)

    if is_damaged:
        collector.report(ContentIssueKind.DAMAGED_CONTENT)

    # Miras kalan sözlüğü pikepdf belgeyi açarken sayfaya taşır; atalar
    # yeniden aranmaz.
    scope = ResourceScope(
        collector.page, (), None, page.obj.get("/Resources")
    )
    black = initial_paint("/DeviceGray", scope.category(COLOR_SPACES))
    ContentInterpreter(
        collector,
        scope,
        GraphicsState(fill=black, stroke=black),
        page.obj,
        is_doubtful=is_damaged,
    ).run(ContentStreams(streams))

    return collector


def _page_streams(page: pikepdf.Page) -> list[Object]:
    """`/Contents` dizisinin elemanları, dizideki sırasıyla. Hiç yoksa sayfa
    boştur."""
    contents = page.obj.get("/Contents")

    if contents is None:
        return []

    return list(contents) if isinstance(contents, Array) else [contents]
