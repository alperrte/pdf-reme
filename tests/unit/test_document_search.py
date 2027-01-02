"""Belge içi aramanın sonuç sınırı, bırakılması ve sürdürülmesi."""

import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QObject

from pdf_reme.application.document_layout.text_search import SearchQuery
from pdf_reme.application.editing.session import SearchablePage
from pdf_reme.presentation.editor.document_search import (
    MAX_MATCHES,
    DocumentSearch,
    SearchStatus,
)


class FakeWorker:
    """Son okuma isteğini tutar; yanıtını test verir."""

    def __init__(self):
        self.reads = []
        self.cancelled = 0

    def submit(self, work, on_done, _on_error, *, lane, on_cancelled):
        read = []
        session = SimpleNamespace(
            page_text=lambda page_id, check_cancelled: read.append(page_id)
        )
        work(session, None)
        self.reads.append((read[0], on_done, on_cancelled))

        return object()

    def cancel_lanes(self, lane):
        self.cancelled += 1


@pytest.fixture
def worker():
    return FakeWorker()


@pytest.fixture
def parent():
    QCoreApplication.instance() or QCoreApplication([])
    parent = QObject()
    yield parent
    parent.deleteLater()


def _state(order, pages=None):
    pages = pages or {name: SimpleNamespace(id=name) for name in order}

    return SimpleNamespace(
        order=tuple(order), pages=pages, page_count=len(order)
    )


def _search(worker, parent, page_count, query="a"):
    state = _state([f"sayfa {number}" for number in range(page_count)])
    search = DocumentSearch(worker, state, parent)
    search.open()
    search.search(SearchQuery(query))

    return search


def _answer(worker, text):
    _, on_done, _ = worker.reads[-1]
    on_done(SearchablePage(text, is_complete=True))


def test_search_stops_at_the_limit(worker, parent):
    search = _search(worker, parent, page_count=3)
    _answer(worker, "a" * (MAX_MATCHES - 1))
    assert search.status is SearchStatus.SEARCHING
    assert not search.is_full

    _answer(worker, "a" * (MAX_MATCHES + 5))

    assert search.is_full
    assert search.status is SearchStatus.DONE
    assert len(search.matches) == 2 * MAX_MATCHES - 1
    # Üçüncü sayfa okunmaz.
    assert [page for page, *_ in worker.reads] == ["sayfa 0", "sayfa 1"]


def _wait(condition):
    end = time.monotonic() + 5

    while not condition():
        assert time.monotonic() < end
        QCoreApplication.processEvents()


def test_a_result_is_shown_when_the_limit_leaves_its_page_unread(
    worker, parent
):
    search = _search(worker, parent, page_count=3, query="b")
    _answer(worker, "b")
    _wait(lambda: search.active)
    _answer(worker, "a" * MAX_MATCHES)
    search.set_position(1)
    search.search(SearchQuery("a"))
    _wait(lambda: search.active)

    assert search.is_full
    assert search.active_index == 0


def test_the_nearest_result_replaces_one_deleted_while_closed(worker, parent):
    search = _search(worker, parent, page_count=5)

    for _ in range(5):
        _answer(worker, "a")

    _wait(lambda: search.active)
    search.choose(search.matches[2])
    search.close()
    pages = {
        name: page
        for name, page in search._state.pages.items()
        if name != "sayfa 2"
    }
    search.set_state(_state(list(pages), pages))
    search.open()
    _wait(lambda: search.active)

    assert search.active.page_id == "sayfa 3"


def test_a_read_left_for_another_job_is_asked_again(worker, parent):
    search = _search(worker, parent, page_count=1)
    _, _, on_cancelled = worker.reads[-1]
    on_cancelled()

    assert [page for page, *_ in worker.reads] == ["sayfa 0", "sayfa 0"]

    _answer(worker, "a b a")
    assert search.status is SearchStatus.DONE
    assert len(search.matches) == 2


def test_closing_leaves_the_running_read(worker, parent):
    search = _search(worker, parent, page_count=2)
    _, _, on_cancelled = worker.reads[-1]
    search.close()
    on_cancelled()

    assert worker.cancelled == 1
    assert len(worker.reads) == 1
    assert search.status is SearchStatus.IDLE


def test_an_unreadable_page_is_counted_not_searched(worker, parent):
    search = _search(worker, parent, page_count=1)
    _, on_done, _ = worker.reads[-1]
    on_done(None)

    assert search.status is SearchStatus.DONE
    assert search.incomplete_pages == 1
    assert search.matches == []
