"""Düzenlenen belge: kaynağın bellekteki, sürümlü kopyası."""

import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pikepdf
from pikepdf import Name, Object, Stream

from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.source import PageReference
from pdf_reme.infrastructure.pdf.document_source import FileFingerprint
from pdf_reme.infrastructure.pdf.fonts.embedding import FontFile
from pdf_reme.infrastructure.pdf.fonts.substitution import embed
from pdf_reme.infrastructure.pdf.opened_document import OpenedDocument

_CONTENTS, _RESOURCES = "/Contents", "/Resources"
# qpdf, geçmişten düşen veya geri alınan akışları belge kapanana kadar bellekte
# tutar; bu yüzden geçmişin uzunluğu belleği tek başına sınırlamaz. Sıkışmış
# bir sayfa içeriği genellikle 100 KiB altındadır: binlerce değişikliğe yeter.
_NEW_OBJECT_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class PageObjects:
    """Sayfanın düzenlemeyle değişen iki girdisi; sayfada yoksa None.

    Eski akışlar hiçbir zaman yerinde değiştirilmez. Bu yüzden nesneleri
    yeniden bağlamak, sayfayı bayt bayt eski haline getirir."""

    contents: Object | None
    resources: Object | None


class WorkingDocument(OpenedDocument):
    """Sayfa her değiştiğinde sürümü artar; geri alınca da eski sayıya
    dönülmez. Dosyanın kendisi yalnızca okunur."""

    def __init__(
        self, source: Path, pdf: pikepdf.Pdf, fingerprint: FileFingerprint
    ) -> None:
        super().__init__(source, pdf, fingerprint)
        self._revisions: dict[int, int] = {}
        self._stored_bytes = 0

    @property
    def pdf(self) -> pikepdf.Pdf:
        return self._open_pdf()

    def objects(self, reference: PageReference) -> PageObjects:
        page = self.page(reference).obj

        return PageObjects(page.get(_CONTENTS), page.get(_RESOURCES))

    def put(self, index: int, objects: PageObjects) -> None:
        """Sürümü değiştirmez: denetimi geçmeyen değişiklik geri konurken
        sayfa hiç değişmemiş sayılır."""
        page = self.pdf.pages[index].obj

        for key, value in (
            (_CONTENTS, objects.contents),
            (_RESOURCES, objects.resources),
        ):
            if value is not None:
                page[key] = value
            elif key in page:
                del page[key]

    def new_stream(self, data: bytes) -> Stream:
        compressed = zlib.compress(data)
        self._store(len(compressed))

        return self.pdf.make_stream(compressed, Filter=Name.FlateDecode)

    def new_font(self, font: FontFile, characters: Mapping[int, str]) -> Object:
        """Yalnızca verilen harfleri taşıyan paketli font."""
        embedded = embed(self.pdf, font, characters)
        descriptor = embedded.DescendantFonts[0].FontDescriptor
        self._store(len(descriptor.FontFile2.read_raw_bytes()))

        return embedded

    def commit(self, index: int) -> PageReference:
        """Sayfanın eski referanslarını geçersiz kılar."""
        self._revisions[index] = self._revision(index) + 1

        return self.page_reference(index)

    def _store(self, size: int) -> None:
        self._stored_bytes += size

        if self._stored_bytes > _NEW_OBJECT_BYTES:
            raise EditRefusedError(EditRefusalReason.SESSION_FULL)

    def _revision(self, index: int) -> int:
        return self._revisions.get(index, 0)
