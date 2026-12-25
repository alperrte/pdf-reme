"""Sayfaların QtPdf ile çizilmesi."""

from functools import cache

from PySide6.QtCore import QCoreApplication, QEventLoop, QSize, QThread
from PySide6.QtGui import QImage
from PySide6.QtPdf import (
    QPdfDocument,
    QPdfDocumentRenderOptions,
    QPdfPageRenderer,
)


def draw_page(
    document: QPdfDocument,
    index: int,
    size: QSize,
    annotations: bool = False,
) -> QImage:
    """Zemini saydam görüntü; sayfa çizilemezse boş (`isNull`).

    `QPdfDocument.render` bitene kadar bütün Python kodunu, dolayısıyla
    arayüzü de durdurur. Arka plandaki işler sayfayı bu yüzden Qt'nin
    kendi iş parçacığında çizdirir."""
    _keep_engine_loaded()
    options = QPdfDocumentRenderOptions()

    if annotations:
        options.setRenderFlags(
            QPdfDocumentRenderOptions.RenderFlag.Annotations
        )

    application = QCoreApplication.instance()

    # Arayüz iş parçacığında beklerken başka olaylar işlenmemeli.
    if (
        application is None
        or QThread.currentThread() == application.thread()
        or document.status() != QPdfDocument.Status.Ready
    ):
        return document.render(index, size, options)

    return _draw_in_background(document, index, size, options)


@cache
def _keep_engine_loaded() -> QPdfDocument:
    """Qt, son belge silinince PDF motorunu kapatır, sonrakinde yeniden
    başlatır ve her seferinde biraz bellek kaybeder. Boş bir belge motoru
    açık tutar."""
    return QPdfDocument()


def _draw_in_background(
    document: QPdfDocument,
    index: int,
    size: QSize,
    options: QPdfDocumentRenderOptions,
) -> QImage:
    images: list[QImage] = []
    loop = QEventLoop()

    def on_rendered(page, image_size, image, *_) -> None:
        images.append(image)
        loop.quit()

    renderer = QPdfPageRenderer()
    renderer.setRenderMode(QPdfPageRenderer.RenderMode.MultiThreaded)
    renderer.setDocument(document)
    renderer.pageRendered.connect(on_rendered)

    # 0: istek kabul edilmedi, yanıt gelmez.
    if renderer.requestPage(index, size, options):
        loop.exec()

    return images[0] if images else QImage()
