"""Düzenlenen belge: kaynağın bellekteki, sürümlü kopyası."""

import zlib
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pikepdf
from pikepdf import Array, Dictionary, Name, Object, Stream

from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.source import PageReference
from pdf_reme.infrastructure.pdf.document_source import FileFingerprint
from pdf_reme.infrastructure.pdf.fonts.embedding import FontFile
from pdf_reme.infrastructure.pdf.fonts.substitution import embed
from pdf_reme.infrastructure.pdf.opened_document import OpenedDocument

_CONTENTS, _RESOURCES, _ROTATE = "/Contents", "/Resources", "/Rotate"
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


@dataclass(slots=True)
class _Budget:
    """Oturumun belgelere eklediği verinin toplamı."""

    used: int = 0


class WorkingDocument(OpenedDocument):
    """Sayfa her değiştiğinde sürümü artar; geri alınca da eski sayıya
    dönülmez. Dosyanın kendisi yalnızca okunur."""

    def __init__(
        self, source: Path, pdf: pikepdf.Pdf, fingerprint: FileFingerprint
    ) -> None:
        super().__init__(source, pdf, fingerprint)
        self._revisions: dict[int, int] = {}
        self._budget = _Budget()
        self._recorded: list[Stream] | None = None

    @property
    def pdf(self) -> pikepdf.Pdf:
        return self._open_pdf()

    def objects(self, reference: PageReference) -> PageObjects:
        page = self.page(reference).obj

        return PageObjects(page.get(_CONTENTS), page.get(_RESOURCES))

    def put(self, index: int, objects: PageObjects) -> None:
        """Sürümü değiştirmez: denetimi geçmeyen değişiklik geri konurken
        sayfa hiç değişmemiş sayılır."""
        page = self.page_object(index).obj
        _set_entry(page, _CONTENTS, objects.contents)
        _set_entry(page, _RESOURCES, objects.resources)

    def rotation_entry(self, index: int) -> Object | int | None:
        return self.page_object(index).obj.get(_ROTATE)

    def put_rotation(self, index: int, entry: Object | int | None) -> None:
        _set_entry(self.page_object(index).obj, _ROTATE, entry)

    def renumber(self, numbers: Mapping[int, int]) -> None:
        """Yeni numaradan dosyadaki sıraya; verilmeyen sayfalara ulaşılmaz."""
        self._pages = {
            number: self._pages[index] for number, index in numbers.items()
        }

    def copy_page(self, index: int, number: int) -> None:
        """Sayfa ağacına girmeyen kopya. Akışlar ve kaynaklar ortaktır; hiçbiri
        yerinde değiştirilmediği için iki sayfa birbirini etkilemez."""
        entries = self.page_object(index).obj.items()
        self._add_page(
            number,
            Dictionary(
                {key: value for key, value in entries if key != "/Parent"}
            ),
        )

    def add_blank_page(self, number: int, width: float, height: float) -> None:
        self._add_page(
            number,
            Dictionary(
                Type=Name.Page,
                MediaBox=Array([0, 0, width, height]),
                Contents=self.pdf.make_stream(b""),
                Resources=Dictionary(),
            ),
        )

    def forget_page(self, number: int) -> None:
        del self._pages[number]

    def share_budget(self, other: "WorkingDocument") -> None:
        """Bellek sınırı oturumundur, belge başına değil."""
        self._budget = other._budget

    @contextmanager
    def recording(self) -> Iterator[list[Stream]]:
        """Bu sırada eklenen veriler; değişiklik uygulanmazsa `release` ile
        geri verilir."""
        self._recorded = streams = []

        try:
            yield streams
        finally:
            self._recorded = None

    def release(self, streams: Iterable[Stream]) -> None:
        """Hiçbir sayfa halinin kullanmadığı verileri bellekten atar."""
        for stream in streams:
            self._budget.used -= len(stream.read_raw_bytes())
            stream.write(b"")

    def new_stream(self, data: bytes) -> Stream:
        stream = self.pdf.make_stream(
            zlib.compress(data), Filter=Name.FlateDecode
        )
        self._store(stream)

        return stream

    def new_font(self, font: FontFile, characters: Mapping[int, str]) -> Object:
        """Yalnızca verilen harfleri taşıyan paketli font."""
        embedded = embed(self.pdf, font, characters)
        descriptor = embedded.DescendantFonts[0].FontDescriptor
        self._store(descriptor.FontFile2)

        return embedded

    def commit(self, index: int) -> PageReference:
        """Sayfanın eski referanslarını geçersiz kılar."""
        self._revisions[index] = self._revision(index) + 1

        return self.page_reference(index)

    def _add_page(self, number: int, page: Dictionary) -> None:
        self._pages[number] = pikepdf.Page(self.pdf.make_indirect(page))

    def _store(self, stream: Stream) -> None:
        self._budget.used += len(stream.read_raw_bytes())

        if self._recorded is not None:
            self._recorded.append(stream)

        if self._budget.used > _NEW_OBJECT_BYTES:
            raise EditRefusedError(EditRefusalReason.SESSION_FULL)

    def _revision(self, index: int) -> int:
        return self._revisions.get(index, 0)


def _set_entry(page: Object, key: str, value: Object | int | None) -> None:
    if value is not None:
        page[key] = value
    elif key in page:
        del page[key]
