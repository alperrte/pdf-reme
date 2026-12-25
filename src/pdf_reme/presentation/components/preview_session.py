"""Önizleme oturumunun iş parçacığı yönetimi: açma, çizim ve kapatma tek
sırada yürür; en çok bir istek bekler ve yalnız en yenisi gösterilir."""

import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from pdf_reme.application.compression.cancellation import (
    CompressionCancelled,
)
from pdf_reme.presentation.backend_gateway import OperationError
from pdf_reme.presentation.widgets.task_runner import TaskRunner

logger = logging.getLogger(__name__)

DEBOUNCE_MS = 200
_RELEASE_WAIT_MS = 5_000


class _Handle:
    """Bir dosyanın oturumu. Kilit, işlerin üst üste binmesini önler; atılan
    oturum, süren iş biter bitmez kapanır."""

    def __init__(
        self,
        path: str,
        open_session: Callable[[str], object],
    ) -> None:
        self._path = path
        self._open_session = open_session
        self.session = None
        self.failed = False
        self._lock = threading.Lock()
        self._discarded = False

    def open(self) -> int:
        def operation() -> int:
            self.session = self._open_session(self._path)

            return self.session.page_count

        return self.run(operation)

    def run(self, operation: Callable[[], object]):
        try:
            with self._lock:
                return operation()
        finally:
            if self._discarded:
                self._close_if_idle()

    def discard(self) -> None:
        self._discarded = True
        self._close_if_idle()

    def _close_if_idle(self) -> None:
        if not self._lock.acquire(blocking=False):
            return

        try:
            session, self.session = self.session, None

            if session is not None:
                session.close()
        finally:
            self._lock.release()


class PreviewSession(QObject):
    """`open_session(yol)`, `page_count`, `render(sayfa, seçenekler, iptal)`
    ve `close` sunan bir oturum döner. `to_layers`, çizimden (öncesi,
    sonrası) piramitlerini iş parçacığında üretir."""

    # Sayfa sayısı.
    opened = Signal(int)
    # (sayfa, çizim, öncesi piramidi, sonrası piramidi)
    rendered = Signal(int, object, object, object)
    # (hata kodu, sayfa; dosya açılamadıysa 0)
    failed = Signal(str, int)
    busy_changed = Signal(bool)

    def __init__(
        self,
        open_session: Callable[[str], object],
        to_layers: Callable[[object], tuple[tuple, tuple]],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)

        self._open_session = open_session
        self._to_layers = to_layers

        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_succeeded)
        self._runner.errored.connect(self._on_errored)
        self._runner.cancelled.connect(self._on_cancelled)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DEBOUNCE_MS)
        self._timer.timeout.connect(self._pump)

        # Seçili dosyanın oturumu ve iş parçacığında açık olan oturum.
        self._wanted: _Handle | None = None
        self._live: _Handle | None = None
        self._request: tuple[int, object] | None = None
        self._dirty = False
        self._generation = 0
        # Süren iş: ("open" | "close" | "render", oturum, istek no, sayfa).
        self._job: tuple[str, _Handle, int, int] | None = None
        self._paused = False
        self._closing = False
        self._busy = False

    @property
    def is_idle(self) -> bool:
        return (
            not self._runner.is_running
            and not self._timer.isActive()
            and self._live is self._wanted
        )

    def open(self, path: str | None) -> None:
        self._closing = False
        self._timer.stop()
        self._runner.cancel()
        self._wanted = _Handle(path, self._open_session) if path else None
        self._request = None
        self._dirty = False
        self._pump()

    def request(
        self,
        page_number: int,
        options: object,
        *,
        immediate: bool = False,
    ) -> None:
        self._generation += 1
        self._request = (page_number, options)
        self._dirty = True
        self._runner.cancel()

        if immediate:
            self._timer.stop()
            self._pump()
        else:
            self._timer.start()
            self._sync_busy()

    def pause(self) -> None:
        """Asıl işlem sürerken önizleme çizilmez."""
        self._paused = True

        if self._job is not None and self._job[0] == "render":
            self._runner.cancel()
            self._dirty = True

        self._sync_busy()

    def resume(self) -> None:
        self._paused = False
        self._pump()

    def exclusive(
        self,
        task: Callable[..., object],
    ) -> Callable[..., object]:
        """`task`, süren bir önizleme işiyle aynı anda çalışmaz."""
        handle = self._wanted

        if handle is None:
            return task

        return lambda *args: handle.run(lambda: task(*args))

    def release(self) -> None:
        """Oturumu hemen kapatır; dosya silinmeden önce gerekir."""
        self._timer.stop()
        self._runner.cancel()
        self._runner.wait(_RELEASE_WAIT_MS)
        self._drop_handles()

    def shutdown(self) -> None:
        self._closing = True
        self._timer.stop()
        self._runner.stop(_RELEASE_WAIT_MS)
        self._drop_handles()

    def _drop_handles(self) -> None:
        for handle in (self._live, self._wanted):
            if handle is not None:
                handle.discard()

        self._live = self._wanted = self._request = None
        self._dirty = False
        self._sync_busy()

    def _pump(self) -> None:
        """Boştaysa sıradaki işi başlatır."""
        if not self._closing and not self._runner.is_running:
            self._start_next()

        self._sync_busy()

    def _start_next(self) -> None:
        if self._live is not self._wanted:
            if self._live is not None:
                stale, self._live = self._live, None
                self._start("close", stale, stale.discard)
                return

            self._live = self._wanted

            if self._live is not None:
                self._start("open", self._live, self._live.open)

            return

        handle = self._live

        if (
            handle is None
            or handle.failed
            or not self._dirty
            or self._paused
            or self._timer.isActive()
        ):
            return

        page_number, options = self._request
        self._dirty = False

        def task(cancellation):
            def render():
                if handle.session is None:
                    raise CompressionCancelled

                preview = handle.session.render(
                    page_number, options, cancellation
                )
                cancellation.raise_if_cancelled()

                return preview

            preview = handle.run(render)

            return preview, *self._to_layers(preview)

        self._start("render", handle, task, page_number, cancellable=True)

    def _start(
        self,
        kind: str,
        handle: _Handle,
        task: Callable[..., object],
        page_number: int = 0,
        *,
        cancellable: bool = False,
    ) -> None:
        self._job = (kind, handle, self._generation, page_number)
        self._runner.run(task, cancellable=cancellable)

    def _on_succeeded(self, result) -> None:
        kind, handle, generation, page_number = self._job
        self._job = None

        if handle is self._wanted:
            if kind == "open":
                self.opened.emit(result)
            elif kind == "render" and generation == self._generation:
                self.rendered.emit(page_number, *result)

        self._pump()

    def _on_errored(self, error) -> None:
        kind, handle, generation, page_number = self._job
        self._job = None

        if isinstance(error, OperationError):
            reason = error.reason
        else:
            logger.error(
                "Önizleme beklenmedik şekilde başarısız oldu: %s",
                type(error).__name__,
            )
            reason = "unknown"

        if handle is self._wanted:
            if kind == "open":
                handle.failed = True
                self.failed.emit(reason, 0)
            elif kind == "render" and generation == self._generation:
                self.failed.emit(reason, page_number)

        self._pump()

    def _on_cancelled(self) -> None:
        self._job = None
        self._pump()

    def _sync_busy(self) -> None:
        busy = (
            self._wanted is not None
            and not self._wanted.failed
            and not self._paused
            and (self._dirty or self._job is not None)
        )

        if busy != self._busy:
            self._busy = busy
            self.busy_changed.emit(busy)
