"""Açık belgede arama. Sayfaların metni arka planda okunur, eşleşmeler
arayüzü bekletmeyecek kısa dilimlerle bulunur."""

from bisect import bisect_left
from dataclasses import dataclass
from enum import Enum, auto

from PySide6.QtCore import QElapsedTimer, QObject, QTimer, Signal

from pdf_reme.application.document_layout.text_search import (
    SearchQuery,
    has_letters,
)
from pdf_reme.application.editing.pages import PageId, SessionPage
from pdf_reme.application.editing.session import SearchablePage
from pdf_reme.presentation.editor.document_state import DocumentState
from pdf_reme.presentation.editor.session_worker import Job, SessionWorker

_LANE = "search"
# Arayüzü tutmadan art arda aranan süre.
_SLICE_MS = 8
# Sonuçlar gelirken gösterilenler en çok bu sıklıkta yenilenir.
_ANNOUNCE_MS = 30
# Fazlası ne listelenir ne gezilir; sonuç sayısı "10.000+" gösterilir.
MAX_MATCHES = 10_000
# Bellekte tutulan belge metni; binlerce sayfalık bir kitaptan fazladır.
_MAX_CHARACTERS = 20_000_000
_SNIPPET_BEFORE, _SNIPPET_AFTER = 30, 70

Span = tuple[int, int]


class SearchStatus(Enum):
    # Sorgu yok.
    IDLE = auto()
    SEARCHING = auto()
    DONE = auto()


@dataclass(frozen=True, slots=True)
class Match:
    page_id: PageId
    span: Span


@dataclass(frozen=True, slots=True)
class Snippet:
    """Geçiş ve aynı bloktaki çevresi."""

    before: str
    match: str
    after: str


class DocumentSearch(QObject):
    # Sorgu, sonuçlar, etkin sonuç veya ilerleme değişti.
    changed = Signal()
    # Etkin sonuç gösterilmeli: sayfa ve geçiş.
    match_chosen = Signal(object)

    def __init__(
        self, worker: SessionWorker, state: DocumentState, parent: QObject
    ) -> None:
        super().__init__(parent)

        self._worker = worker
        self._state = state
        self.is_open = False
        self._query = SearchQuery("")
        # Sayfa değişince kaydı geçersizdir. Okunamayan sayfanınki None'dır.
        self._texts: dict[
            PageId, tuple[SessionPage, SearchablePage | None]
        ] = {}
        self._spans: dict[PageId, tuple[Span, ...]] = {}
        self._count = 0
        self._active: Match | None = None
        # Etkin sonuç buradan sonraki ilk geçiştir: sayfanın sırası ve yeri.
        self._anchor = (0, 0)
        self._follows_edit = False
        self._job: Job | None = None
        # Bulunulan sayfa; oradan başlanır.
        self._position = 0
        self._ordered: list[Match] | None = None

        self._slices = QTimer(self)
        self._slices.setSingleShot(True)
        self._slices.setInterval(0)
        self._slices.timeout.connect(self._work)
        self._announcing = QTimer(self)
        self._announcing.setSingleShot(True)
        self._announcing.setInterval(_ANNOUNCE_MS)
        self._announcing.timeout.connect(self._announce)

    # ------------------------------------------------------------------
    # Durum

    @property
    def query(self) -> SearchQuery:
        return self._query

    @property
    def status(self) -> SearchStatus:
        if self._query.is_empty or not self.is_open:
            return SearchStatus.IDLE

        if self.searched_pages < self._state.page_count and not self.is_full:
            return SearchStatus.SEARCHING

        return SearchStatus.DONE

    @property
    def searched_pages(self) -> int:
        return len(self._spans)

    @property
    def page_count(self) -> int:
        return self._state.page_count

    @property
    def is_full(self) -> bool:
        """Arama, sonuç sınırına ulaştığı için durdu."""
        return self._count >= MAX_MATCHES

    @property
    def matches(self) -> list[Match]:
        """Belgedeki sırayla."""
        if self._ordered is None:
            self._ordered = [
                Match(page_id, span)
                for page_id in self._state.order
                for span in self._spans.get(page_id, ())
            ]

        return self._ordered

    @property
    def active(self) -> Match | None:
        return self._active

    @property
    def active_index(self) -> int | None:
        if self._active is None:
            return None

        rows = {page_id: row for row, page_id in enumerate(self._state.order)}

        return bisect_left(
            self.matches,
            (rows[self._active.page_id], self._active.span),
            key=lambda match: (rows[match.page_id], match.span),
        )

    def spans_on(self, page: SessionPage) -> tuple[Span, ...]:
        """Sayfanın güncel halindeki geçişler."""
        if not self.is_open or self._state.pages.get(page.id) is not page:
            return ()

        return self._spans.get(page.id, ())

    @property
    def has_text(self) -> bool:
        """Okunan sayfaların birinde harf var mı?"""
        return any(
            known is not None and has_letters(known.text)
            for _, known in self._texts.values()
        )

    @property
    def incomplete_pages(self) -> int:
        """Yazısının bir bölümü veya tamamı okunamayan sayfalar."""
        return sum(
            known is None or not known.is_complete
            for _, known in self._texts.values()
        )

    def position_of(self, match: Match) -> int:
        return self._state.order.index(match.page_id)

    def snippet(self, match: Match) -> Snippet:
        text = self._texts[match.page_id][1].text
        start, end = match.span
        before = text[max(0, start - _SNIPPET_BEFORE) : start]
        after = text[end : end + _SNIPPET_AFTER]

        return Snippet(
            _shown(before.rpartition("\n")[2]),
            _shown(text[start:end]),
            _shown(after.partition("\n")[0]),
        )

    # ------------------------------------------------------------------
    # Kullanıcının istekleri

    def open(self) -> None:
        self.is_open = True

        # Kapalıyken silinen sonucun yerine en yakını bulunur.
        if self._active is None:
            self._announcing.start()

        self._work()
        self.changed.emit()

    def close(self) -> None:
        self.is_open = False
        self._slices.stop()
        self._worker.cancel_lanes(_LANE)
        self.changed.emit()

    def set_position(self, position: int) -> None:
        self._position = position

    def search(self, query: SearchQuery) -> None:
        if query == self._query:
            return

        # Sorgu uzadıkça bulunulan geçişte kalınır.
        self._anchor = (
            (self.position_of(self._active), self._active.span[0])
            if self._active
            else (self._position, 0)
        )
        self._follows_edit = False
        self._query = query
        self._active = None
        self._drop_spans()
        self._announcing.start()
        self._work()

    def step(self, direction: int) -> None:
        """Sonraki (1) veya önceki (-1) geçiş; uçta başa döner."""
        matches = self.matches

        if not matches:
            return

        current = self.active_index

        if current is None:
            self.choose(matches[0 if direction > 0 else -1])
        else:
            self.choose(matches[(current + direction) % len(matches)])

    def choose(self, match: Match) -> None:
        # Belge, sonuç listesi yenilenmeden değişmiş olabilir.
        if match.span in self._spans.get(match.page_id, ()):
            self._active = match
            self.changed.emit()
            self.match_chosen.emit(match)

    def set_state(self, state: DocumentState) -> None:
        """Değişen sayfalar yeniden aranır; eski halin geçişleri bırakılır."""
        previous, self._state = self._state, state
        self._texts = {
            page_id: known
            for page_id, known in self._texts.items()
            if state.pages.get(page_id) is known[0]
        }
        self._spans = {
            page_id: spans
            for page_id, spans in self._spans.items()
            if page_id in self._texts
        }
        self._count = sum(map(len, self._spans.values()))
        self._ordered = None
        self._position = min(self._position, state.page_count - 1)

        if self._active and self._active.page_id not in self._spans:
            page_id, span = self._active.page_id, self._active.span
            self._anchor = (
                (state.order.index(page_id), span[0])
                if page_id in state.pages
                else (
                    min(
                        previous.order.index(page_id), state.page_count - 1
                    ),
                    0,
                )
            )
            self._follows_edit = True
            self._active = None

        if self.is_open:
            self._announcing.start()
            self._slices.start()

    # ------------------------------------------------------------------
    # Okuma ve eşleştirme

    def _drop_spans(self) -> None:
        self._spans = {}
        self._count = 0
        self._ordered = None

    def _work(self) -> None:
        """Metni bilinen sayfalarda arar, sonra okunmamış ilk sayfayı
        ister."""
        if not self.is_open or self._query.is_empty:
            return

        clock = QElapsedTimer()
        clock.start()
        unread = None

        for page in self._pages():
            if page.id in self._spans:
                continue

            if self.is_full:
                break

            if page.id not in self._texts:
                unread = unread or page
                continue

            if clock.elapsed() >= _SLICE_MS:
                self._slices.start()
                return

            self._find_on(page)

        if unread is not None and not self.is_full:
            self._read(unread)

    def _pages(self) -> list[SessionPage]:
        order = self._state.order

        return [
            self._state.pages[page_id]
            for page_id in order[self._position :] + order[: self._position]
        ]

    def _find_on(self, page: SessionPage) -> None:
        known = self._texts[page.id][1]
        spans = (
            tuple(self._query.find(known.text)[:MAX_MATCHES]) if known else ()
        )
        self._spans[page.id] = spans
        self._count += len(spans)
        self._ordered = None

        if not self._announcing.isActive():
            self._announcing.start()

    def _read(self, page: SessionPage) -> None:
        if self._job is not None:
            return

        def finish() -> None:
            self._job = None
            self._work()

        def keep(text: SearchablePage | None) -> None:
            if self._state.pages.get(page.id) is page:
                self._texts[page.id] = (
                    page,
                    text if self._has_room(text) else None,
                )

            finish()

        self._job = self._worker.submit(
            lambda session, check: session.page_text(
                page.id, check_cancelled=check
            ),
            keep,
            lambda _error: keep(None),
            lane=_LANE,
            on_cancelled=finish,
        )

    def _has_room(self, text: SearchablePage | None) -> bool:
        return (
            text is None
            or len(text.text)
            + sum(
                len(known.text) for _, known in self._texts.values() if known
            )
            <= _MAX_CHARACTERS
        )

    # ------------------------------------------------------------------
    # Etkin sonuç

    def _announce(self) -> None:
        if self._active is None and not self._query.is_empty:
            self._active = self._first_from_anchor()

            # Düzenleme sürerken görünüm yerinden oynamaz.
            if self._active is not None and not self._follows_edit:
                self.changed.emit()
                self.match_chosen.emit(self._active)
                return

        self.changed.emit()

    def _first_from_anchor(self) -> Match | None:
        """Aradaki sayfalar daha aranacaksa None: daha yakındaki bir geçiş
        sonradan çıkabilir."""
        unsearched = () if self.is_full else None
        row, start = self._anchor
        order = self._state.order
        row = min(row, len(order) - 1)
        nearby = self._spans.get(order[row], unsearched)

        if nearby is None:
            return None

        if self._follows_edit and nearby:
            return Match(
                order[row], min(nearby, key=lambda span: abs(span[0] - start))
            )

        for span in nearby:
            if span[0] >= start:
                return Match(order[row], span)

        for page_id in order[row + 1 :] + order[:row]:
            spans = self._spans.get(page_id, unsearched)

            if spans is None:
                return None

            if spans:
                return Match(page_id, spans[0])

        return Match(order[row], nearby[0]) if nearby else None


def _shown(text: str) -> str:
    return text.replace("\0", "\N{REPLACEMENT CHARACTER}")
