"""İndirme hızı ve kalan süre: son birkaç saniyenin ortalaması."""

import time
from collections import deque
from collections.abc import Callable

_WINDOW_SECONDS = 4.0
# Bundan kısa sürenin ortalaması yanıltıcıdır.
_MINIMUM_SECONDS = 1.5


class TransferRate:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        # (zaman, o ana dek alınan bayt)
        self._samples: deque[tuple[float, int]] = deque()

    def add(self, received: int) -> None:
        now = self._clock()
        self._samples.append((now, received))

        # Pencereden eski örneklerin yalnız sonuncusu başlangıç olarak kalır.
        while (
            len(self._samples) > 2
            and self._samples[1][0] <= now - _WINDOW_SECONDS
        ):
            self._samples.popleft()

    def bytes_per_second(self) -> float | None:
        """Henüz güvenilir bir ölçüm yoksa None."""
        if not self._samples:
            return None

        (start, first), (end, last) = self._samples[0], self._samples[-1]

        if end - start < _MINIMUM_SECONDS:
            return None

        return (last - first) / (end - start)

    def seconds_left(self, total: int) -> float | None:
        speed = self.bytes_per_second()

        if not speed:
            return None

        return (total - self._samples[-1][1]) / speed
