"""İlerleme bildirimi: aşama ve geri gitmeyen tek bir oran."""

from collections.abc import Callable
from enum import Enum


class CompressionStage(str, Enum):
    CONVERTING_COLORS = "converting_colors"
    ANALYZING = "analyzing"
    COMPRESSING = "compressing"
    RASTERIZING = "rasterizing"
    VALIDATING = "validating"
    PUBLISHING = "publishing"


# (aşama, işin bütününe göre 0-1 oran, deneme numarası; deneme dışında 0)
ProgressCallback = Callable[[CompressionStage, float, int], None]
# (aşama, tek adımın kendi içindeki 0-1 oran)
StepCallback = Callable[[CompressionStage, float], None]


class ProgressTracker:
    """Adımların kendi oranlarını işin bütünündeki dilimlere yerleştirir."""

    def __init__(self, callback: ProgressCallback | None = None) -> None:
        self._callback = callback
        self._ratio = 0.0

    @property
    def ratio(self) -> float:
        return self._ratio

    def report(
        self,
        stage: CompressionStage,
        ratio: float,
        attempt: int = 0,
    ) -> None:
        self._ratio = max(self._ratio, min(ratio, 1.0))

        if self._callback is not None:
            self._callback(stage, self._ratio, attempt)

    def step(self, end: float, attempt: int = 0) -> StepCallback:
        """Şimdiki orandan `end`e uzanan dilimin bildiricisi."""
        start = self._ratio
        width = max(end - start, 0.0)

        def report_step(stage: CompressionStage, fraction: float) -> None:
            self.report(stage, start + width * fraction, attempt)

        return report_step
