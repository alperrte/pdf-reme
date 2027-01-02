"""Sayfadaki harfler ve onları çizen metin durumu."""

from dataclasses import dataclass
from enum import Enum, IntEnum

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Point, Quad
from pdf_reme.domain.document.source import (
    ResourceCategory,
    ResourceReference,
    SourceReference,
)
from pdf_reme.domain.document.values import (
    DocumentValueError,
    finite_number,
    require_index,
    require_type,
)


class Unresolved(Enum):
    """Değerin neden bilinmediği. Bilinmeyen değerin yerine siyah renk veya
    boş metin gibi bir varsayılan yazılmaz."""

    # Belgede yok, okunamıyor veya kaynaklar birbiriyle çelişiyor.
    UNKNOWN = "unknown"
    # Belgede var ama model bu türü taşımıyor: desen, özel renk uzayı gibi.
    UNSUPPORTED = "unsupported"


class ColorSpace(Enum):
    """Değer, renk bileşenlerinin sayısıdır."""

    GRAY = 1
    RGB = 3
    CMYK = 4


@dataclass(frozen=True, slots=True)
class Color:
    space: ColorSpace
    # Her biri 0 ile 1 arasında.
    components: tuple[float, ...]

    def __post_init__(self) -> None:
        require_type(self.space, ColorSpace)
        # Küme gibi sırasız bir koleksiyonda bileşenler karışırdı.
        require_type(self.components, tuple | list)
        components = tuple(finite_number(item) for item in self.components)
        object.__setattr__(self, "components", components)

        if len(components) != self.space.value or not all(
            0 <= item <= 1 for item in components
        ):
            raise DocumentValueError(
                f"Geçersiz {self.space.name} rengi: {components}"
            )


class TextRenderingMode(IntEnum):
    """PDF `Tr` işlecinin değerleri."""

    FILL = 0
    STROKE = 1
    FILL_STROKE = 2
    INVISIBLE = 3
    FILL_CLIP = 4
    STROKE_CLIP = 5
    FILL_STROKE_CLIP = 6
    CLIP = 7


@dataclass(frozen=True, slots=True)
class TextStyle:
    """Metin çizilirken geçerli olan durum. Uzunluklar metin uzayındadır;
    sayfadaki boy ayrıca metin ve sayfa matrislerine bağlıdır."""

    font: ResourceReference | Unresolved
    size: float
    fill_color: Color | Unresolved
    character_spacing: float = 0.0
    word_spacing: float = 0.0
    # 1, `Tz` işlecinin %100 değeridir.
    horizontal_scale: float = 1.0
    rise: float = 0.0
    rendering_mode: TextRenderingMode = TextRenderingMode.FILL
    stroke_color: Color | Unresolved = Unresolved.UNKNOWN
    # Bir kırpma alanı geçerli: yazının bir bölümü veya tamamı görünmeyebilir.
    is_clipped: bool = False

    def __post_init__(self) -> None:
        for name in (
            "size",
            "character_spacing",
            "word_spacing",
            "horizontal_scale",
            "rise",
        ):
            object.__setattr__(self, name, finite_number(getattr(self, name)))

        # None gibi bir değer, bilinen font veya renk sanılmamalıdır.
        require_type(self.font, ResourceReference | Unresolved)
        require_type(self.fill_color, Color | Unresolved)
        require_type(self.rendering_mode, TextRenderingMode)
        require_type(self.stroke_color, Color | Unresolved)
        require_type(self.is_clipped, bool)


@dataclass(frozen=True, slots=True)
class Glyph:
    """Bir karakter kodunun sayfaya çizdiği tek biçim.

    Kod, metin ve görüntü üç ayrı şeydir: `code` fontun kendi numarasıdır,
    `text` onun Unicode karşılığıdır, `quad` sayfada kapladığı yerdir. "ﬁ"
    gibi bir birleşik harf iki, birleşen im taşıyan harf birden çok Unicode
    karakteri taşıyabilir."""

    source: SourceReference
    # Kodun komut içindeki yeri: `TJ` dizisindeki sıra (sayılar dahil) ve o
    # metnin kaçıncı baytı. Tek metin yazan komutlarda ilki 0'dır.
    element: int
    offset: int
    # Baştaki sıfırlar ve uzunluk anlamlıdır: b"\0A" ile b"A" ayrı kodlardır.
    code: bytes
    text: str | Unresolved
    style: TextStyle
    # Taban çizgisindeki başlangıç; `rise` dahildir. Fontların yükseklikleri
    # farklı olduğundan `quad` köşelerinden bulunamaz.
    origin: Point
    # Bir sonraki harfin başlangıcına giden vektör; harf ve sözcük aralığı
    # dahil, `TJ` ayarı hariçtir. Boyu sıfırsa yön `quad` tabanındadır.
    advance: Point
    # Fontun bildirdiği yükseklik ve harf genişliği. Çizilen piksellerin
    # sınırı değildir; harf bu alandan taşabilir.
    quad: Quad
    # Okuma sırasında bulunan engeller. Boş küme "engel bulunmadı" demektir;
    # düzenlenebilirlik kararını V2-04'ün analizi verir.
    reasons: frozenset[EditabilityReason]

    def __post_init__(self) -> None:
        # Bir sayfada yüz binlerce harf kurulur; tam türler tek koşulda geçer.
        if not (
            type(self.source) is SourceReference
            and type(self.style) is TextStyle
            and type(self.origin) is Point
            and type(self.advance) is Point
            and type(self.quad) is Quad
        ):
            require_type(self.source, SourceReference)
            require_type(self.style, TextStyle)
            require_type(self.origin, Point)
            require_type(self.advance, Point)
            require_type(self.quad, Quad)

        if not (
            type(self.element) is int
            and type(self.offset) is int
            and self.element >= 0
            and self.offset >= 0
        ):
            require_index(self.element)
            require_index(self.offset)

        # Değiştirilebilir türler (bytearray, set) ve alt sınıflar modele
        # sızmamalıdır.
        if type(self.code) is not bytes or not self.code:
            raise DocumentValueError("Karakter kodu boş olmayan bytes olmalıdır.")

        if type(self.reasons) is not frozenset:
            raise DocumentValueError("Engeller frozenset olmalıdır.")

        for reason in self.reasons:
            require_type(reason, EditabilityReason)

        if type(self.text) not in (str, Unresolved):
            raise DocumentValueError(
                f"Geçersiz metin türü: {type(self.text).__name__}"
            )

        if not self.text:
            raise DocumentValueError(
                "Karşılığı bulunamayan harfin metni Unresolved olmalıdır."
            )

        font = self.style.font

        if isinstance(font, ResourceReference):
            font.ensure_usable_from(self.source, ResourceCategory.FONT)

        if Unresolved in (type(self.text), type(font)) and not self.reasons:
            raise DocumentValueError(
                "Metni veya fontu bilinmeyen harf engelsiz sayılamaz."
            )
