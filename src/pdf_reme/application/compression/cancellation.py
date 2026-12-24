"""İşbirlikçi iptal: uzun işler aralıklarla belirteci denetler."""

import threading


class CompressionCancelled(Exception):
    """Hata sayılmaz; hiçbir adım bunu yakalayıp işe devam etmez."""

    def __init__(self) -> None:
        super().__init__("Sıkıştırma iptal edildi.")


class CancellationToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled:
            raise CompressionCancelled
