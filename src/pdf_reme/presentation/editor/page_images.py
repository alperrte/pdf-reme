"""Sayfa görüntüleri: yalnızca istenen sayfalar, arka planda çizilir."""

from collections import OrderedDict
from collections.abc import Iterable
from math import sqrt

import shiboken6
from PySide6.QtCore import QObject, QSize, Signal
from PySide6.QtGui import QImage
from PySide6.QtPdf import (
    QPdfDocument,
    QPdfDocumentRenderOptions,
    QPdfPageRenderer,
)

from pdf_reme.application.editing.pages import RenderSource
from pdf_reme.presentation.backend_gateway import can_draw

# Değişen her sayfa ayrı bir dosyadır; hepsi açık tutulmaz.
_OPEN_DOCUMENTS = 8
_CACHE_BYTES = 192 * 1024 * 1024
# Daha büyüğü (yüksek yakınlaşmada geniş sayfa) bu boyutta çizilip büyütülür.
_MAX_PIXELS = 20_000_000

Request = tuple[RenderSource, QSize]
_Key = tuple[RenderSource, int, int]


class PageImages(QObject):
    """Görüntü, çizildiği dosyayla anılır. Değişen sayfanın dosyası da
    değiştiği için eski görüntü yeni sayfanın yerine geçemez."""

    image_ready = Signal(object)
    # Dosya açılamadı veya çizilemedi: silinmiş eski bir kopya olabilir.
    failed = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self._documents: OrderedDict[object, QPdfDocument] = OrderedDict()
        self._images: OrderedDict[_Key, QImage] = OrderedDict()
        self._bytes = 0
        self._wanted: dict[str, list[Request]] = {}
        self._broken: set[RenderSource] = set()
        self._active: tuple[int, _Key, RenderSource] | None = None

        self._options = QPdfDocumentRenderOptions()
        self._options.setRenderFlags(
            QPdfDocumentRenderOptions.RenderFlag.Annotations
        )
        self._renderer = QPdfPageRenderer(self)
        self._renderer.setRenderMode(
            QPdfPageRenderer.RenderMode.MultiThreaded
        )
        self._renderer.pageRendered.connect(self._on_rendered)

    def want(self, channel: str, requests: Iterable[Request]) -> None:
        """Kanalın önceki isteklerinin yerine geçer; sıra önceliktir. Kanallar
        ilk istendikleri sırayla çizilir."""
        self._wanted[channel] = [
            (source, _limited(size)) for source, size in requests
        ]
        self._request_next()

    def find(self, source: RenderSource, size: QSize) -> QImage | None:
        """Bu boyuttaki, yoksa eni en yakın görüntü."""
        size = _limited(size)
        key = _key(source, size)

        if key not in self._images:
            keys = [other for other in self._images if other[0] == source]

            if not keys:
                return None

            key = min(keys, key=lambda other: abs(other[1] - size.width()))

        self._images.move_to_end(key)

        return self._images[key]

    def is_broken(self, source: RenderSource) -> bool:
        return source in self._broken

    def hold(self, source: RenderSource) -> None:
        """Geçici dosyayı silinmeden önce açar."""
        self._document(source)

    def clear(self) -> None:
        """Dosyaları bırakır; süren çizim bitmeden dönmez."""
        self._renderer.setDocument(None)
        self._active = None
        self._wanted.clear()
        self._broken.clear()
        self._images.clear()
        self._bytes = 0

        while self._documents:
            _release(self._documents.popitem()[1])

    def _request_next(self) -> None:
        if self._active is not None:
            return

        for requests in self._wanted.values():
            for source, size in requests:
                key = _key(source, size)

                if key in self._images or source in self._broken:
                    continue

                document = self._document(source)

                if document is not None:
                    self._renderer.setDocument(document)
                    # 0: istek kabul edilmedi, yanıt gelmez.
                    number = self._renderer.requestPage(
                        source.index, size, self._options
                    )

                    if number:
                        self._active = number, key, source
                        self._trim_documents()
                        return

                self._mark_broken(source)

    def _document(self, source: RenderSource) -> QPdfDocument | None:
        document = self._documents.get(source.path)

        if document is None:
            # Hazır dosya da denetlenir: çizim uygulamanın içinde yapılır.
            if not can_draw(source.path):
                return None

            document = QPdfDocument(self)

            if (
                document.load(str(source.path))
                is not QPdfDocument.Error.None_
            ):
                _release(document)
                return None

            self._documents[source.path] = document

        self._documents.move_to_end(source.path)

        return document

    def _trim_documents(self) -> None:
        # Sondaki, çizilmekte olan belgedir.
        while len(self._documents) > _OPEN_DOCUMENTS:
            _release(self._documents.popitem(last=False)[1])

    def _on_rendered(
        self,
        _index: int,
        _size: QSize,
        image: QImage,
        _options: object,
        number: int,
    ) -> None:
        # Bırakılan belgeden gecikmiş yanıt.
        if self._active is None or number != self._active[0]:
            return

        _, key, source = self._active
        self._active = None

        if image.isNull():
            self._mark_broken(source)
        else:
            self._keep(key, image)
            self.image_ready.emit(source)

        self._request_next()

    def _mark_broken(self, source: RenderSource) -> None:
        self._broken.add(source)
        self.failed.emit(source)

    def _keep(self, key: _Key, image: QImage) -> None:
        self._images[key] = image
        self._bytes += image.sizeInBytes()
        # İstenen görüntü atılırsa durmadan yeniden çizilirdi.
        wanted = {
            _key(*request)
            for requests in self._wanted.values()
            for request in requests
        }

        for old in list(self._images):
            if self._bytes <= _CACHE_BYTES:
                return

            if old not in wanted:
                self._bytes -= self._images.pop(old).sizeInBytes()


def _key(source: RenderSource, size: QSize) -> _Key:
    return source, size.width(), size.height()


def _limited(size: QSize) -> QSize:
    pixels = size.width() * size.height()

    if pixels <= _MAX_PIXELS:
        return size

    scale = sqrt(_MAX_PIXELS / pixels)

    return QSize(
        max(1, int(size.width() * scale)), max(1, int(size.height() * scale))
    )


def _release(document: QPdfDocument) -> None:
    # Qt dosyayı close() sonrasında da nesne yok edilene kadar kilitli tutar.
    document.close()
    shiboken6.delete(document)
