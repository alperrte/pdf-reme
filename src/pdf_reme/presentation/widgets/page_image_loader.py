from collections.abc import Iterable

from PySide6.QtCore import QObject, QSize, Signal
from PySide6.QtGui import QImage
from PySide6.QtPdf import QPdfDocument, QPdfPageRenderer


class PageImageLoader(QObject):
    """İstenen sayfaları Qt'nin iş parçacığında, arayüzü bekletmeden çizer.

    Sayfalar tek tek gönderilir: istek listesi değişince (kaydırma, yakınlaşma)
    artık gerekmeyen sayfalar hiç çizilmez.
    """

    # Sayfa sırası (0 tabanlı), zemini saydam görüntü (çizilemezse boş)
    image_ready = Signal(int, QImage)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self._wanted: list[tuple[int, QSize]] = []
        self._active_request: int | None = None

        self._renderer = QPdfPageRenderer(self)
        self._renderer.setRenderMode(
            QPdfPageRenderer.RenderMode.MultiThreaded
        )
        self._renderer.pageRendered.connect(self._on_rendered)

    def set_document(self, document: QPdfDocument | None) -> None:
        """Bekleyen istekleri bırakır. Belge kapatılmadan önce None verilir:
        süren çizim bitmeden dönmez, dosya kilidi güvenle çözülür."""
        self._wanted = []
        self._active_request = None
        self._renderer.setDocument(document)

    def want(self, pages: Iterable[tuple[int, QSize]]) -> None:
        """Önceki istek listesinin yerine geçer; sıra çizim önceliğidir."""
        self._wanted = list(pages)
        self._request_next()

    def _request_next(self) -> None:
        while self._active_request is None and self._wanted:
            index, size = self._wanted.pop(0)

            # 0: istek kabul edilmedi, yanıt gelmez.
            self._active_request = (
                self._renderer.requestPage(index, size) or None
            )

    def _on_rendered(
        self,
        index: int,
        _size: QSize,
        image: QImage,
        _options: object,
        request: int,
    ) -> None:
        # Önceki belgeden gecikmiş yanıt.
        if request != self._active_request:
            return

        self._active_request = None
        self.image_ready.emit(index, image)
        self._request_next()
