"""Oturum iş parçacığının sırası, iptali ve kapanışı."""

import threading
import time

import pytest
from PySide6.QtCore import QCoreApplication

from pdf_reme.presentation.editor.session_worker import SessionWorker

WAIT_SECONDS = 10


class FakeSession:
    def __init__(self):
        self.thread = threading.get_ident()
        self.is_closed = False

    def close(self):
        assert threading.get_ident() == self.thread
        self.is_closed = True


@pytest.fixture(scope="module")
def application():
    return QCoreApplication.instance() or QCoreApplication([])


@pytest.fixture
def opened(application):
    return []


@pytest.fixture
def worker(opened):
    def open_session():
        opened.append(FakeSession())
        return opened[-1]

    worker = SessionWorker(open_session)
    yield worker
    worker.shutdown(WAIT_SECONDS * 1000)


def wait(condition):
    end = time.monotonic() + WAIT_SECONDS

    while not condition():
        assert time.monotonic() < end
        QCoreApplication.processEvents()
        time.sleep(0.001)


def test_jobs_run_in_order_on_the_thread_of_the_session(worker, opened):
    results = []

    for number in range(3):
        worker.submit(
            lambda session, _, number=number: (
                number,
                session.thread == threading.get_ident(),
            ),
            results.append,
        )

    wait(lambda: len(results) == 3)

    assert results == [(0, True), (1, True), (2, True)]
    assert opened[0].thread != threading.get_ident()
    assert len(opened) == 1


def test_newer_request_replaces_the_one_in_its_lane(worker):
    gate = threading.Event()
    results = []
    worker.submit(lambda *_: gate.wait(WAIT_SECONDS), lane="other")
    worker.submit(lambda *_: "old", results.append, lane="preview")
    worker.submit(lambda *_: "new", results.append, lane="preview")
    gate.set()

    wait(lambda: results)

    assert results == ["new"]


def test_change_cancels_requests_and_is_not_cancelled_itself(worker):
    started, gate = threading.Event(), threading.Event()
    results = []

    def read(_session, check_cancelled):
        started.set()
        gate.wait(WAIT_SECONDS)
        check_cancelled()
        return "read"

    worker.submit(read, results.append, results.append, lane="preview")
    assert started.wait(WAIT_SECONDS)
    worker.submit(lambda *_: "changed", results.append)
    assert worker.is_busy
    worker.submit(lambda *_: "later", results.append, lane="preview")
    gate.set()

    wait(lambda: len(results) == 2)

    assert results == ["changed", "later"]
    assert not worker.is_busy


def test_error_is_reported_and_the_next_job_still_runs(worker):
    errors, results = [], []

    def fail(*_):
        raise ValueError("bozuk")

    worker.submit(fail, results.append, errors.append)
    worker.submit(lambda *_: "next", results.append)

    wait(lambda: results)

    assert [str(error) for error in errors] == ["bozuk"]


def test_closing_cancels_the_running_job_and_closes_the_session(
    worker, opened
):
    started = threading.Event()
    results = []

    def run(_session, check_cancelled):
        started.set()

        while True:
            check_cancelled()
            time.sleep(0.001)

    worker.submit(run, results.append, results.append)
    assert started.wait(WAIT_SECONDS)

    worker.shutdown(WAIT_SECONDS * 1000)
    QCoreApplication.processEvents()

    assert opened[0].is_closed
    assert results == []


def test_background_job_makes_way_for_every_other_one(worker):
    """Belgeyi değiştirmeyen istek de arka plandaki aramayı bekletmez."""
    started, results, left = threading.Event(), [], []

    def search(_session, check_cancelled):
        started.set()

        while True:
            check_cancelled()
            time.sleep(0.001)

    worker.submit(
        search,
        results.append,
        results.append,
        lane="search",
        on_cancelled=lambda: left.append("search"),
    )
    assert started.wait(WAIT_SECONDS)
    worker.submit(lambda *_: "page", results.append, lane="pages")

    wait(lambda: results)

    assert left == ["search"]
    assert results == ["page"]
