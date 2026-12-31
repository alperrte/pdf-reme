from collections.abc import Callable

from PySide6.QtCore import (
    QEventLoop,
    QObject,
    Qt,
    QThread,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QGuiApplication

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)

# Bundan uzun süren kısa işlerde bekleme imleci gösterilir.
_WAIT_CURSOR_DELAY_MS = 300
# Kapanan sayfa, iptal edilen işini en çok bu kadar bekler.
SHUTDOWN_WAIT_MS = 5_000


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


def stop_thread(thread: QThread, timeout_ms: int) -> bool:
    """Bitmesi istenen iş parçacığını en çok `timeout_ms` bekler. Süresinde
    bitmeyen, uygulama çıkarken beklenir."""
    if thread.wait(timeout_ms):
        return True

    thread.setParent(None)
    _abandoned.append(thread)

    return False


def wait_for_abandoned_tasks() -> None:
    # Sırada bekleyen küçük resimler okunmaz, okunmakta olan biter.
    QThreadPool.globalInstance().clear()
    QThreadPool.globalInstance().waitForDone()

    while _abandoned:
        _abandoned.pop().wait()


# Sonucu beklenen `call_in_background` işleri.
_active_calls: list[QThread] = []


def is_call_in_progress() -> bool:
    return bool(_active_calls)


def call_in_background(function: Callable[..., object], *args, **kwargs):
    """İşlevi iş parçacığında çalıştırıp sonucunu bekler; hatası çağırana iletilir.

    Akışı bölmeye değmeyen kısa işler (dosya inceleme gibi) içindir: pencere
    boyanmaya devam eder, kullanıcı girdisi iş bitene dek sırada bekler.
    """
    outcome: list[tuple[bool, object]] = []
    loop = QEventLoop()
    cursor_timer = QTimer(loop)
    cursor_timer.setSingleShot(True)
    cursor_timer.timeout.connect(
        lambda: QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    )

    def run() -> None:
        # İş parçacığı sınırı: her hata çağırana iletilir.
        try:
            outcome.append((True, function(*args, **kwargs)))
        except Exception as error:  # noqa: BLE001
            outcome.append((False, error))

    thread = _TaskThread(run)
    thread.finished.connect(loop.quit)
    thread.start()
    cursor_timer.start(_WAIT_CURSOR_DELAY_MS)
    _active_calls.append(thread)

    loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)

    # Uygulama kapanırken döngü işten önce biter.
    thread.wait()
    _active_calls.remove(thread)

    if cursor_timer.isActive():
        cursor_timer.stop()
    else:
        QGuiApplication.restoreOverrideCursor()

    succeeded, payload = outcome[0]

    if not succeeded:
        raise payload

    return payload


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
        self._stopped = False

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
        self._stopped = False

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

    def wait(self, timeout_ms: int) -> None:
        if self._thread is not None:
            self._thread.wait(timeout_ms)

    def finish(self) -> None:
        """Kapanış: işi yarıda kesmeden bitmesini bekler; sonucu bildirmez."""
        self._stopped = True

        if self._thread is not None:
            self._thread.wait()

    def stop(self, timeout_ms: int) -> None:
        """Kapanış: işi iptal eder ve en çok `timeout_ms` bekler.

        Süresinde bitmeyen iş, uygulama çıkarken beklenir. Sonuç bildirilmez.
        """
        self._stopped = True
        self.cancel()
        thread = self._thread

        if thread is not None and not stop_thread(thread, timeout_ms):
            thread.finished.disconnect(self._on_finished)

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

        # Kapanan sayfa sonuç iletisi göstermez.
        if self._stopped:
            return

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
