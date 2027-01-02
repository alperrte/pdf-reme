"""Düzenleme oturumunu açan, kullanan ve kapatan tek iş parçacığı."""

from collections.abc import Callable
from dataclasses import dataclass, field
from queue import SimpleQueue

from PySide6.QtCore import QObject, QThread, Signal

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.application.editing.backend import CancelCheck
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.presentation.widgets.task_runner import stop_thread

Work = Callable[[EditingSession, CancelCheck], object]
Callback = Callable[[object], object]
Action = Callable[[], object]


@dataclass(eq=False)
class Job:
    work: Work
    on_done: Callback | None
    on_error: Callback | None
    # Aynı kanaldaki yeni istek eskisini geçersiz kılar. Kanalsız iş belgeyi
    # değiştirir veya kaydeder ve kendiliğinden iptal edilmez.
    lane: str | None
    # Verilirse iş arka plandadır: başka bir iş gelince bırakılır ve bu
    # çağrılır.
    on_cancelled: Action | None = None
    cancellation: CancellationToken = field(default_factory=CancellationToken)
    result: object = None
    error: Exception | None = None


class _SessionThread(QThread):
    job_finished = Signal(object)

    def __init__(self, open_session: Callable[[], EditingSession]) -> None:
        super().__init__()

        self._open_session = open_session
        self._jobs: SimpleQueue[Job | None] = SimpleQueue()

    def add(self, job: Job) -> None:
        self._jobs.put(job)

    def close(self) -> None:
        """Sıradaki işler iptal edilmiş olmalıdır; yalnızca atlanırlar."""
        self._jobs.put(None)

    def run(self) -> None:
        session: EditingSession | None = None

        while (job := self._jobs.get()) is not None:
            check_cancelled = job.cancellation.raise_if_cancelled

            # İş parçacığı sınırı: her hata arayüze iletilir.
            try:
                check_cancelled()

                if session is None:
                    session = self._open_session()

                job.result = job.work(session, check_cancelled)
            except Exception as error:  # noqa: BLE001
                job.error = error

            self.job_finished.emit(job)

        if session is not None:
            session.close()


class SessionWorker(QObject):
    """Bir belgenin işlerini sırayla yapar; sonuçlar arayüzün iş parçacığında
    bildirilir. Belge ilk işle birlikte açılır."""

    # Belgeyi değiştiren veya kaydeden bir iş sürüyor mu?
    busy_changed = Signal(bool)

    def __init__(
        self,
        open_session: Callable[[], EditingSession],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)

        self._waiting: list[Job] = []
        self._is_closed = False
        self._thread = _SessionThread(open_session)
        self._thread.job_finished.connect(self._on_finished)
        self._thread.start()

    @property
    def is_busy(self) -> bool:
        return any(job.lane is None for job in self._waiting)

    def submit(
        self,
        work: Work,
        on_done: Callback | None = None,
        on_error: Callback | None = None,
        *,
        lane: str | None = None,
        on_cancelled: Action | None = None,
    ) -> Job:
        """Belgeyi değiştiren iş, okuma isteklerini iptal eder: sonuçları
        eski sayfaya ait olurdu. Gerekiyorsa arayüz yeniden ister."""
        was_busy = self.is_busy
        self.cancel_lanes(lane)
        self._stop_background()
        job = Job(work, on_done, on_error, lane, on_cancelled)
        self._waiting.append(job)
        self._thread.add(job)
        self._report_busy(was_busy)

        return job

    def cancel_lanes(self, lane: str | None = None) -> None:
        """`lane` kanalındaki, verilmezse bütün kanallardaki istekler."""
        for job in self._waiting:
            if job.lane is not None and lane in (None, job.lane):
                job.cancellation.cancel()

    def _stop_background(self) -> None:
        for job in self._waiting:
            if job.on_cancelled is not None:
                job.cancellation.cancel()

    def close(self) -> None:
        """Beklemeden kapatır; süren iş iptal edilir, sonucu bildirilmez."""
        if self._is_closed:
            return

        self._is_closed = True

        for job in self._waiting:
            job.cancellation.cancel()

        self._waiting.clear()
        self._thread.finished.connect(self.deleteLater)
        self._thread.close()

    def shutdown(self, timeout_ms: int) -> None:
        """Uygulama kapanırken: geçici dosyaların silinmesini bekler."""
        self.close()
        stop_thread(self._thread, timeout_ms)

    def _on_finished(self, job: Job) -> None:
        if self._is_closed:
            return

        was_busy = self.is_busy
        self._waiting.remove(job)
        self._report_busy(was_busy)

        # Vazgeçilen isteğin sonucu eskidir. Belgeyi değiştiren iş ise iptal
        # geç geldiyse tamamlanmıştır ve bildirilir.
        if job.lane is not None and (
            job.cancellation.is_cancelled
            or isinstance(job.error, CompressionCancelled)
        ):
            if job.on_cancelled is not None:
                job.on_cancelled()

            return

        if job.error is None:
            if job.on_done is not None:
                job.on_done(job.result)
        elif job.on_error is not None:
            job.on_error(job.error)

    def _report_busy(self, was_busy: bool) -> None:
        if self.is_busy != was_busy:
            self.busy_changed.emit(self.is_busy)
