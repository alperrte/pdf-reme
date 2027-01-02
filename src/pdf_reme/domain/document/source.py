"""Bir nesnenin dosyadaki yerini gösteren referanslar.

Referans yalnızca üretildiği belge açılışında ve sayfa sürümünde geçerlidir.
Nesne numarası, kaynak adı veya metnin kendisi kimlik değildir: numaralar
kayıtta değişir, ad yalnızca kendi sözlüğünde anlamlıdır, aynı metin birçok
kez geçebilir."""

from dataclasses import dataclass
from enum import Enum
from uuid import UUID

from pdf_reme.domain.document.values import (
    DocumentValueError,
    require_index,
    require_type,
)


class StaleReferenceError(Exception):
    """Referans başka bir belgeye veya sayfanın eski bir sürümüne ait.

    Bozuk PDF için yakalanan `ValueError` ve `RuntimeError` ailelerinden
    değildir: "dosya hasarlı" sanılıp yutulmamalıdır."""


@dataclass(frozen=True, slots=True)
class PageReference:
    """Bir belge açılışındaki sayfanın belirli bir sürümü."""

    # Her açılışta yeni üretilir; aynı dosya yeniden açılınca da değişir.
    document_id: UUID
    index: int
    # Sayfanın içeriği her değiştiğinde artar. Geri alma da değişikliktir;
    # kullanılmış bir sayıya dönülmez.
    revision: int = 0

    def __post_init__(self) -> None:
        require_type(self.document_id, UUID)
        require_index(self.index)
        require_index(self.revision)

    def ensure_current(self, current: "PageReference") -> None:
        if self != current:
            raise StaleReferenceError(
                f"Referans güncel değil: sayfa {self.index}, "
                f"sürüm {self.revision}."
            )


@dataclass(frozen=True, slots=True, order=True)
class StreamPosition:
    """Çözülmüş içerik akışında bir bayt."""

    # Sayfanın `/Contents` dizisindeki sıra; aynı akış dizide iki kez
    # bulunabileceği için nesne numarası kullanılmaz. Formda hep 0'dır.
    stream: int
    offset: int

    def __post_init__(self) -> None:
        if (
            type(self.stream) is int
            and type(self.offset) is int
            and self.stream >= 0
            and self.offset >= 0
        ):
            return

        require_index(self.stream)
        require_index(self.offset)


@dataclass(frozen=True, slots=True)
class ContentSpan:
    """Komutun işlenenleri dahil bayt aralığı: `start` dahil, `end` hariç.

    PDF bir komutu akışlar arasında bölebilir; iki uç bu yüzden farklı
    akışlarda olabilir. Her uç, komutun kendi baytının bulunduğu akışta
    yazılır: `start` ilk baytın yeri, `end` son baytın bir sonrasıdır.
    Akışın sonunda biten komut bu yüzden (akış, uzunluk) ile biter,
    (akış + 1, 0) ile değil; aynı bitişin tek yazılışı olur. Akışların
    uzunluğu burada bilinmediğinden `start` ucunu okuyucu doğru yazar."""

    start: StreamPosition
    end: StreamPosition

    def __post_init__(self) -> None:
        start, end = self.start, self.end

        # Aynı akışta ileri giden aralık; sıralama karşılaştırması gerekmez.
        if (
            type(start) is StreamPosition
            and type(end) is StreamPosition
            and start.stream == end.stream
            and start.offset < end.offset
        ):
            return

        require_type(start, StreamPosition)
        require_type(end, StreamPosition)

        if start >= end or not end.offset:
            raise DocumentValueError(
                f"Geçersiz bayt aralığı: {start} - {end}"
            )


# Sayfadan başlayarak, iç içe form kullanımlarını çizen `Do` komutlarının
# sıraları. Boş yol sayfanın kendi içeriğidir.
FormPath = tuple[int, ...]


def _require_form_path(value: FormPath) -> None:
    if type(value) is not tuple:
        raise DocumentValueError("Form yolu demet olmalıdır.")

    for instruction in value:
        require_index(instruction)


@dataclass(frozen=True, slots=True)
class SourceReference:
    """İçerikteki tek bir komut.

    Aynı formun iki kullanımı aynı baytları paylaşır; onları `form_path`
    ayırır."""

    page: PageReference
    form_path: FormPath
    # Sayfanın veya formun bütün içeriğindeki komut sırası.
    instruction: int
    span: ContentSpan

    def __post_init__(self) -> None:
        require_type(self.page, PageReference)

        # Sayfanın kendi içeriğinde yol boştur.
        if type(self.form_path) is not tuple or self.form_path:
            _require_form_path(self.form_path)

        require_index(self.instruction)
        require_type(self.span, ContentSpan)


class ResourceCategory(Enum):
    """`/Resources` içindeki alt sözlük; aynı ad ikisinde de bulunabilir."""

    FONT = "/Font"
    XOBJECT = "/XObject"


@dataclass(frozen=True, slots=True)
class ObjectId:
    """PDF nesne numarası; yalnızca aynı belge açılışında karşılaştırılır."""

    number: int
    generation: int = 0

    def __post_init__(self) -> None:
        require_index(self.number)
        require_index(self.generation)

        if not self.number:
            raise DocumentValueError("0 numaralı nesne yoktur.")


@dataclass(frozen=True, slots=True)
class ResourceReference:
    """Bir `/Resources` girdisi. Kaynağın kendisidir, kullanımı değildir."""

    page: PageReference
    # Adı tanımlayan sözlüğün sahibi. Kendi `/Resources` sözlüğü olmayan form
    # sayfanınkini kullanır; o zaman kullanımın yolundan kısadır.
    form_path: FormPath
    category: ResourceCategory
    name: str
    # Doğrudan sözlüğe yazılmış kaynağın numarası yoktur.
    object_id: ObjectId | None

    def __post_init__(self) -> None:
        require_type(self.page, PageReference)
        _require_form_path(self.form_path)
        require_type(self.category, ResourceCategory)
        require_type(self.object_id, ObjectId | None)

        if type(self.name) is not str or not self.name.startswith("/"):
            raise DocumentValueError("Kaynak adı / ile başlayan metin olmalıdır.")

    def may_share_object(self, other: "ResourceReference") -> bool:
        """Birini yerinde değiştirmek öbürünü de değiştirebilir mi?

        İkisinin de numarası yoksa aynı sözlükte olup olmadıkları buradan
        anlaşılamaz; paylaşılıyor sayılır."""
        return (
            self.object_id == other.object_id
            and self.page.document_id == other.page.document_id
        )

    def ensure_usable_from(
        self, source: SourceReference, category: ResourceCategory
    ) -> None:
        """Kaynak başka türden, başka sayfadan veya komutu içermeyen bir
        formdansa DocumentValueError verir. Adın hangi sözlükte çözüleceği
        içerik okuyucunun işidir, burada denetlenmez."""
        if (
            self.category is not category
            or (self.page is not source.page and self.page != source.page)
            or source.form_path[: len(self.form_path)] != self.form_path
        ):
            raise DocumentValueError(
                f"{self.name} kaynağı bu komutta kullanılamaz."
            )
