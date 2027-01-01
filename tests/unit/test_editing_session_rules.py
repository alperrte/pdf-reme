"""Oturumun kuralları; PDF tarafının yerinde sahte bir düzenleyici var."""

from threading import Thread
from uuid import uuid4

import pytest

from pdf_reme.application.editing.session import (
    EditingSession,
    SessionClosedError,
    SessionThreadError,
)
from pdf_reme.domain.document.geometry import Box
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.page_geometry import PageGeometry
from pdf_reme.domain.document.source import PageReference

_DOCUMENT = uuid4()
_AREA = Box(0, 0, 600, 800)
_GEOMETRY = PageGeometry(_AREA, _AREA)


class _Editor:
    """Sayfaların harfi yoktur; yalnızca çağrıları sayar."""

    source_order = tuple(range(40))
    text_restriction = None

    def __init__(self):
        self.revisions = [0] * len(self.source_order)
        self.reads = []
        self.closed = 0

    def page_reference(self, index):
        return PageReference(_DOCUMENT, index, self.revisions[index])

    def read_page(self, reference, check_cancelled):
        check_cancelled()
        self.reads.append(reference.index)

        return PageContent(reference, _GEOMETRY)

    def images(self, content, check_cancelled):
        return ()

    def restore(self, states):
        for index in states:
            self.revisions[index] += 1

    def close(self):
        self.closed += 1


class _Cancelled(Exception):
    pass


def _cancel():
    raise _Cancelled


def test_a_closed_session_refuses_every_use():
    editor = _Editor()

    with EditingSession(editor) as session:
        session.close()

    assert editor.closed == 1

    for use in (
        lambda: session.page(0),
        lambda: session.page_count,
        session.undo,
        session.redo,
        session.discard_changes,
    ):
        with pytest.raises(SessionClosedError):
            use()


def test_only_the_thread_that_opened_the_session_uses_it():
    session = EditingSession(_Editor())
    errors = []

    def use():
        for call in (lambda: session.page(0), session.undo, session.close):
            try:
                call()
            except SessionThreadError as error:
                errors.append(error)

    thread = Thread(target=use)
    thread.start()
    thread.join()

    assert len(errors) == 3
    assert session.page(0).content.page.index == 0


def test_pages_are_read_once_while_they_are_near():
    editor = _Editor()
    session = EditingSession(editor)

    for _ in range(2):
        for index in range(16):
            session.page(index)

    assert editor.reads == list(range(16))

    session.page(16)
    session.page(1)
    session.page(0)

    # En uzun süredir bakılmayan sayfa bırakılmıştı.
    assert editor.reads[16:] == [16, 0]


def test_a_cancelled_analysis_leaves_the_session_usable():
    editor = _Editor()
    session = EditingSession(editor)

    with pytest.raises(_Cancelled):
        session.page(3, check_cancelled=_cancel)

    assert editor.reads == []
    assert session.page(3).content.page == editor.page_reference(3)


def test_an_untouched_session_has_nothing_to_undo():
    session = EditingSession(_Editor())

    assert session.undo() is None
    assert session.redo() is None
    assert not session.can_undo
    assert not session.can_redo
    assert not session.has_unsaved_changes
