from collections.abc import Callable

from PySide6.QtCore import QObject, QThread, Signal

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)


class _TaskThread(QThread):
    succeeded = Signal(object)
    errored = Signal(object)
    progressed = Signal(int, str)

    def __init__(
        self,
        task: Callable[..., object],
        wants_progress: bool = False,
        cancellation: CancellationToken | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)

        self._task = task
        self._wants_progress = wants_progress
        self._cancellation = cancellation

    def _report(self, percent: int, text: str = "") -> None:
        self.progressed.emit(max(0, min(100, int(percent))), text)

    def run(self) -> None:
        arguments: list[object] = []

        if self._wants_progress:
            arguments.append(self._report)

        if self._cancellation is not None:
            arguments.append(self._cancellation)

        try:
            result = self._task(*arguments)

        # İş parçacığı sınırı: her hata arayüze iletilir.
        except Exception as error:  # noqa: BLE001
            self.errored.emit(error)
            return

        self.succeeded.emit(result)


# Kapanışta süresinde durmayan işler. Çalışan bir QThread yok edilirse
# süreç çöker; bu yüzden sahipsiz bırakılıp çıkışta beklenirler.
_abandoned: list[QThread] = []


def wait_for_abandoned_tasks() -> None:
    while _abandoned:
        _abandoned.pop().wait()


class TaskRunner(QObject):
    """Uzun süren backend çağrısını arayüzü dondurmadan arka planda çalıştırır.

    Aynı anda tek iş çalışır. Sonuç sinyalleri her zaman ana (arayüz)
    iş parçacığında teslim edilir.
    """

    succeeded = Signal(object)
    errored = Signal(object)
    running_changed = Signal(bool)
    progressed = Signal(int, str)
    # İptal edilen iş; ne `succeeded` ne `errored` yayınlanır.
    cancelled = Signal()

    def __init__(
        self,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)

        self._thread: _TaskThread | None = None
        self._outcome: tuple[bool, object] | None = None
        self._cancellation: CancellationToken | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None

    def run(
        self,
        task: Callable[..., object],
        progress: bool = False,
        cancellable: bool = False,
    ) -> bool:
        """progress=True ise görev `report(percent, text="")`,
        cancellable=True ise ardından bir CancellationToken alır."""

        if self._thread is not None:
            return False

        self._cancellation = CancellationToken() if cancellable else None

        thread = _TaskThread(task, progress, self._cancellation, self)
        thread.progressed.connect(self.progressed)
        thread.succeeded.connect(self._on_succeeded)
        thread.errored.connect(self._on_errored)
        thread.finished.connect(self._on_finished)

        self._thread = thread

        self.running_changed.emit(True)

        thread.start()

        return True

    def cancel(self) -> None:
        """İptal edilemeyen veya bitmiş işte etkisizdir."""
        if self._cancellation is not None:
            self._cancellation.cancel()

    def wait(self, timeout_ms: int = 60_000) -> None:
        if self._thread is not None:
            self._thread.wait(timeout_ms)

    def stop(self, timeout_ms: int) -> None:
        """Kapanış: işi iptal eder ve en çok `timeout_ms` bekler."""
        self.cancel()
        thread = self._thread

        if thread is None or thread.wait(timeout_ms):
            return

        thread.finished.disconnect(self._on_finished)
        thread.setParent(None)
        _abandoned.append(thread)

    def _on_succeeded(self, result: object) -> None:
        self._outcome = (True, result)

    def _on_errored(self, error: object) -> None:
        self._outcome = (False, error)

    def _on_finished(self) -> None:
        # Sonuç sinyalleri finished'ten önce kuyruğa girer; iş parçacığı
        # tamamen bittikten sonra serbest bırakıp sonucu ilet.
        thread = self._thread
        outcome = self._outcome
        cancellation = self._cancellation

        self._thread = None
        self._outcome = None
        self._cancellation = None

        if thread is not None:
            thread.deleteLater()

        self.running_changed.emit(False)

        if outcome is None:
            return

        ok, payload = outcome

        # İptal geç geldiyse ve iş tamamlandıysa sonuç yine bildirilir.
        if ok:
            self.succeeded.emit(payload)
        elif cancellation is not None and cancellation.is_cancelled:
            self.cancelled.emit()
        else:
            self.errored.emit(payload)
