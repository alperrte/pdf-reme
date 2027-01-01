from pathlib import Path

import shiboken6
from PySide6.QtPdf import QPdfDocument

from pdf_reme.presentation.backend_gateway import can_draw
from pdf_reme.presentation.widgets.page_thumbnail_grid import (
    PageThumbnailView,
)


class PdfThumbnailPanel(PageThumbnailView):
    """Dosya yolu verilen PDF'i kendisi açıp kapatan küçük resim görünümü."""

    def load(self, path: str) -> int:
        """PDF'i açar, küçük resim çizimini başlatır; sayfa sayısını döner."""
        self.clear()

        document = QPdfDocument(self)

        if can_draw(Path(path)):
            document.load(path)

        self.set_document(document)

        return self.page_count

    def clear(self) -> None:
        """Belgeyi kapatır; Windows'ta dosya kilidinin çözülmesi için siler."""
        document = self._document
        self.set_document(None)

        if document is not None and shiboken6.isValid(document):
            document.close()

            shiboken6.delete(document)
