"""Numaraların sayfa içeriğiyle çakışmasının arka planda denetimi. En
çok bir denetim sürer; yeni istek eskisini iptal eder."""

import logging
from collections.abc import Sequence

from PySide6.QtCore import QObject, QTimer, Signal

from pdf_reme.application.bates.options import BatesOptions
from pdf_reme.application.bates.overlap import OverlapReport
from pdf_reme.application.bates.plan import DocumentNumbers
from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.widgets.task_runner import TaskRunner

logger = logging.getLogger(__name__)

# Önizleme önce çizilsin.
_DELAY_MS = 350
_STOP_WAIT_MS = 5_000


class OverlapCheck(QObject):
    # `report` veya `is_checking` değişti.
    changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        # None: sonuç henüz yok veya denetlenemedi.
        self.report: OverlapReport | None = None
        # Durdurulan denetimin geç gelen sonucu gösterilmez.
        self._is_wanted = False
        self._scan = backend_gateway.BatesOverlapScan()
        self._request: (
            tuple[list[tuple[str, DocumentNumbers]], BatesOptions] | None
        ) = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_succeeded)
        self._runner.errored.connect(self._on_errored)
        self._runner.cancelled.connect(self._continue)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_DELAY_MS)
        self._timer.timeout.connect(self._start)

    @property
    def is_checking(self) -> bool:
        return self._is_wanted and (
            self._request is not None or self._runner.is_running
        )

    def request(
        self,
        documents: Sequence[tuple[str, DocumentNumbers]],
        options: BatesOptions,
    ) -> None:
        self.report = None
        self._is_wanted = True
        self._request = list(documents), options
        self._runner.cancel()
        self._timer.start()
        self.changed.emit()

    def release(self) -> None:
        """Denetimi durdurur ve dosyalar kapanana kadar bekler."""
        self.stop()
        self._runner.wait(_STOP_WAIT_MS)

    def stop(self) -> None:
        self._timer.stop()
        self._is_wanted = False
        self._request = None
        self.report = None
        self._runner.cancel()
        self.changed.emit()

    def shutdown(self) -> None:
        self._timer.stop()
        self._request = None
        self._runner.stop(_STOP_WAIT_MS)

    def _start(self) -> None:
        if (
            self._request is None
            or self._runner.is_running
            or self._timer.isActive()
        ):
            return

        documents, options = self._request
        self._request = None
        self._runner.run(
            lambda cancellation: self._scan.scan(
                documents, options, cancellation
            ),
            cancellable=True,
        )

    def _on_succeeded(self, report: OverlapReport) -> None:
        # Bu sırada ayar değiştiyse sonuç eskimiştir.
        if self._is_wanted and self._request is None:
            self.report = report

        self._continue()

    def _on_errored(self, error: Exception) -> None:
        logger.error(
            "Çakışma denetimi başarısız oldu: %s", type(error).__name__
        )
        self._continue()

    def _continue(self) -> None:
        self._start()
        self.changed.emit()
