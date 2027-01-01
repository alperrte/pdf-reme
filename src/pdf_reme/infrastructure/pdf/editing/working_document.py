"""Düzenlenen belge: kaynağın bellekteki, sürümlü kopyası."""

import zlib
from collections.abc import (
    Callable,
    Collection,
    Hashable,
    Iterable,
    Iterator,
    Mapping,
)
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
from pdf_reme.infrastructure.pdf.editing.new_image import (
    FileImage,
    ImageSamples,
    icc_dictionary,
)
from pdf_reme.infrastructure.pdf.fonts.embedding import FontFile
from pdf_reme.infrastructure.pdf.fonts.substitution import embed
from pdf_reme.infrastructure.pdf.opened_document import OpenedDocument

ObjectNumber = tuple[int, int]

_CONTENTS, _RESOURCES, _ROTATE = "/Contents", "/Resources", "/Rotate"
# Geri alınabilecek ve yinelenebilecek adımların verisi bellekte durur; büyük
# görsellerde geçmişin uzunluğu belleği tek başına sınırlamaz. Sıkışmış bir
# sayfa içeriği genellikle 100 KiB altındadır: binlerce değişikliğe yeter.
_NEW_OBJECT_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class PageObjects:
    """Sayfanın düzenlemeyle değişen iki girdisi; sayfada yoksa None.

    Eski akışlar hiçbir zaman yerinde değiştirilmez. Bu yüzden nesneleri
    yeniden bağlamak, sayfayı bayt bayt eski haline getirir."""

    contents: Object | None
    resources: Object | None


@dataclass(frozen=True, slots=True)
class _SharedObject:
    value: Object
    streams: tuple[Stream, ...]


@dataclass(slots=True)
class _Budget:
    """Oturumun belgelere eklediği verinin toplamı."""

    used: int = 0
    # Yakında atılacağı için sınıra sayılmayan.
    spared: int = 0


class WorkingDocument(OpenedDocument):
    """Sayfa her değiştiğinde sürümü artar; geri alınca da eski sayıya
    dönülmez. Dosyanın kendisi yalnızca okunur."""

    def __init__(
        self, source: Path, pdf: pikepdf.Pdf, fingerprint: FileFingerprint
    ) -> None:
        super().__init__(source, pdf, fingerprint)
        self._revisions: dict[int, int] = {}
        self._budget = _Budget()
        # Eklenen ve hâlâ bellekte duran verilerin bütçeden harcadığı.
        self._added: dict[ObjectNumber, tuple[Stream, int]] = {}
        self._last_original = pdf.make_indirect(Dictionary()).objgen[0]
        self._recorded: list[Stream] | None = None
        # Aynı font veya görsel ikinci kez eklenince belge büyümez.
        self._shared: dict[Hashable, _SharedObject] = {}
        self._foreign: set[ObjectNumber] = set()
        # Sözlükten çıkarılan adlar. Başka bir nesneye verilselerdi kayıt
        # denetimi özgün belgedeki adı yeni nesneyle karşılaştırırdı.
        self.retired_names: set[str] = set()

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

    def page_entries(self) -> Iterator[tuple[int, Object]]:
        for number, page in self._pages.items():
            yield number, page.obj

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
        """Hiçbir sayfa halinin kullanmadığı verileri bellekten atar.

        qpdf aynı nesneyi başka belgeden ikinci kez kopyalamaz, ilk kopyayı
        verir; bu yüzden onlar boşaltılmaz, yalnızca bütçeden düşülür."""
        released = set()

        for stream in streams:
            # Geçmişle birlikte atılmış olabilir.
            if stream.objgen not in self._added:
                continue

            self._budget.used -= self._added.pop(stream.objgen)[1]

            if stream.objgen not in self._foreign:
                stream.write(b"")

            released.add(stream.objgen)

        self._shared = {
            key: shared
            for key, shared in self._shared.items()
            if released.isdisjoint(item.objgen for item in shared.streams)
        }

    def release_unused(self, used: Collection[ObjectNumber]) -> None:
        """`used` dışındaki eklenmiş verileri atar."""
        self.release([stream for stream, _ in self._unused(used)])

    @contextmanager
    def sparing_unused(self, used: Collection[ObjectNumber]) -> Iterator[None]:
        """`release_unused` ile atılacaklar bu sırada sınıra sayılmaz."""
        size = sum(size for _, size in self._unused(used))
        self._budget.spared += size

        try:
            yield
        finally:
            self._budget.spared -= size

    def _unused(
        self, used: Collection[ObjectNumber]
    ) -> list[tuple[Stream, int]]:
        return [
            added for number, added in self._added.items() if number not in used
        ]

    def new_objects(self, *roots: Object | None) -> frozenset[ObjectNumber]:
        """Köklerden ulaşılan, belgeye sonradan eklenmiş nesneler. Özgün
        nesneler değiştirilmediği için yenilere götürmez."""
        found: set[ObjectNumber] = set()
        pending = list(roots)

        while pending:
            item = pending.pop()

            if not isinstance(item, Object):
                continue

            if item.is_indirect:
                if item.objgen[0] <= self._last_original or (
                    item.objgen in found
                ):
                    continue

                found.add(item.objgen)

            if isinstance(item, Array):
                pending.extend(item)
            elif isinstance(item, Stream):
                pending.extend(item.stream_dict.values())
            elif isinstance(item, Dictionary):
                pending.extend(item.values())

        return frozenset(found)

    def close(self) -> None:
        """Belgenin eklediği veri de onunla gider."""
        self._budget.used -= sum(size for _, size in self._added.values())
        self._added.clear()
        super().close()

    def new_stream(self, data: bytes) -> Stream:
        stream = self.pdf.make_stream(
            zlib.compress(data), Filter=Name.FlateDecode
        )
        self._store(stream)

        return stream

    def new_font(self, font: FontFile, characters: Mapping[int, str]) -> Object:
        """Yalnızca verilen harfleri taşıyan paketli font."""

        def create() -> _SharedObject:
            embedded = embed(self.pdf, font, characters)
            descriptor = embedded.DescendantFonts[0].FontDescriptor

            return _SharedObject(embedded, (descriptor.FontFile2,))

        return self._share((font, frozenset(characters.items())), create)

    def new_image(self, image: FileImage) -> Object:
        def create() -> _SharedObject:
            streams = [self._samples(image.samples)]

            if image.mask is not None:
                streams.append(self._samples(image.mask))
                streams[0].SMask = streams[1]

            if image.samples.profile is not None:
                profile = self.pdf.make_stream(
                    image.samples.profile, icc_dictionary(image.samples)
                )
                streams.append(profile)
                streams[0].ColorSpace = Array([Name.ICCBased, profile])

            return _SharedObject(streams[0], tuple(streams))

        return self._share(image.digest, create)

    def copied_image(self, owner: "WorkingDocument", image: Stream) -> Object:
        """Açık olan `owner` belgesindeki görselin bu belgedeki karşılığı."""
        if owner is self:
            return image

        def create() -> _SharedObject:
            copy = self.pdf.copy_foreign(image)
            mask = copy.get("/SMask")
            streams = (copy, mask) if isinstance(mask, Stream) else (copy,)
            self._foreign.update(stream.objgen for stream in streams)

            return _SharedObject(copy, streams)

        return self._share((owner._document_id, image.objgen), create)

    def commit(self, index: int) -> PageReference:
        """Sayfanın eski referanslarını geçersiz kılar."""
        self._revisions[index] = self._revision(index) + 1

        return self.page_reference(index)

    def _add_page(self, number: int, page: Dictionary) -> None:
        self._pages[number] = pikepdf.Page(self.pdf.make_indirect(page))

    def _samples(self, samples: ImageSamples) -> Stream:
        return self.pdf.make_stream(samples.data, samples.dictionary())

    def _share(
        self, key: Hashable, create: Callable[[], _SharedObject]
    ) -> Object:
        if key not in self._shared:
            self._shared[key] = shared = create()

            for stream in shared.streams:
                self._store(stream)

        return self._shared[key].value

    def _store(self, stream: Stream) -> None:
        if self._recorded is not None:
            self._recorded.append(stream)

        self._spend(stream)

    def _spend(self, stream: Stream) -> None:
        size = len(stream.read_raw_bytes())
        self._added[stream.objgen] = stream, size
        self._budget.used += size

        if self._budget.used - self._budget.spared > _NEW_OBJECT_BYTES:
            raise EditRefusedError(EditRefusalReason.SESSION_FULL)

    def _revision(self, index: int) -> int:
        return self._revisions.get(index, 0)


def _set_entry(page: Object, key: str, value: Object | int | None) -> None:
    if value is not None:
        page[key] = value
    elif key in page:
        del page[key]
