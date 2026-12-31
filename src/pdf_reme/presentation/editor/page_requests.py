"""Oturumdan sayfa sayfa istenen değerler: çizim kaynağı veya metin düzeni."""

from collections.abc import Callable, Iterable

from PySide6.QtCore import QObject, Signal

from pdf_reme.application.editing.backend import CancelCheck
from pdf_reme.application.editing.pages import PageId, SessionPage
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.presentation.editor.session_worker import SessionWorker

Read = Callable[[EditingSession, PageId, CancelCheck], object]


class PageRequests(QObject):
    """Yalnızca istenen sayfaların değerini tutar. Değer, okunduğu sayfa
    haline bağlıdır; sayfa değişince geçersizdir."""

    ready = Signal()

    def __init__(
        self,
        worker: SessionWorker,
        lane: str,
        read: Read,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)

        self._worker = worker
        self._lane = lane
        self._read = read
        self._wanted: dict[str, list[SessionPage]] = {}
        # Okunamayan sayfanın değeri None'dır; yeniden denenmez.
        self._values: dict[PageId, tuple[SessionPage, object]] = {}
        self._is_reading = False

    def find(self, page: SessionPage) -> object | None:
        found = self._values.get(page.id)

        return found[1] if found and found[0] is page else None

    def want(self, channel: str, pages: Iterable[SessionPage]) -> None:
        """Kanalın önceki isteğinin yerine geçer; sıra önceliktir."""
        self._wanted[channel] = list(pages)
        wanted = {page.id for page in self._pages()}
        self._values = {
            page_id: value
            for page_id, value in self._values.items()
            if page_id in wanted
        }
        self._read_next()

    def provide(self, page: SessionPage, value: object) -> None:
        self._values[page.id] = page, value

    def forget(self, value: object) -> None:
        """Artık kullanılamayan değer yeniden okunur."""
        self._values = {
            page_id: known
            for page_id, known in self._values.items()
            if known[1] != value
        }
        self._read_next()

    def restart(self) -> None:
        """Belgeyi değiştiren iş, süren okumayı bildirmeden iptal eder."""
        self._is_reading = False
        self._read_next()

    def _pages(self) -> list[SessionPage]:
        return [page for pages in self._wanted.values() for page in pages]

    def _read_next(self) -> None:
        if self._is_reading:
            return

        for page in self._pages():
            known = self._values.get(page.id)

            if known is None or known[0] is not page:
                self._is_reading = True
                self._worker.submit(
                    lambda session, check, page_id=page.id: self._read(
                        session, page_id, check
                    ),
                    lambda value, page=page: self._keep(page, value),
                    lambda _error, page=page: self._keep(page, None),
                    lane=self._lane,
                )
                return

    def _keep(self, page: SessionPage, value: object) -> None:
        self._is_reading = False
        self._values[page.id] = page, value
        self.ready.emit()
        self._read_next()
