"""Bir sayfanın içeriğinden okunan her şey."""

from dataclasses import dataclass
from enum import Enum

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.occurrences import (
    FormOccurrence,
    ImageOccurrence,
)
from pdf_reme.domain.document.page_geometry import PageGeometry
from pdf_reme.domain.document.source import PageReference, SourceReference
from pdf_reme.domain.document.text import Glyph
from pdf_reme.domain.document.values import DocumentValueError, require_type


class ContentIssueKind(Enum):
    """İçeriğin neden eksiksiz okunamadığı."""

    # Açılamayan akış, okunamayan sözcük veya yarım kalmış komut.
    DAMAGED_CONTENT = "damaged_content"
    # Okuma sınırı aşıldı; hiçbir nesne verilmez.
    LIMIT_EXCEEDED = "limit_exceeded"
    # Kendini çizen form; içine girilmez.
    CYCLIC_FORM = "cyclic_form"
    # Adı `/Resources` içinde bulunmayan font, görsel, form veya renk.
    MISSING_RESOURCE = "missing_resource"
    # Görsel ve form dışındaki `/XObject` türleri.
    UNSUPPORTED_XOBJECT = "unsupported_xobject"
    # `BX … EX` dışında, PDF'te bulunmayan işleç.
    UNKNOWN_OPERATOR = "unknown_operator"
    INVALID_OPERANDS = "invalid_operands"
    # Fazla `Q`, iç içe `BT` veya `BT … ET` dışında kalan yazı.
    UNBALANCED_STATE = "unbalanced_state"
    # Sayfadaki yeri hesaplanamayan görsel veya form.
    INVALID_GEOMETRY = "invalid_geometry"


@dataclass(frozen=True, slots=True)
class ContentIssue:
    """Bir sorun türü sayfada bir kez yer alır; bozuk sayfa milyonlarca kayıt
    üretemez."""

    kind: ContentIssueKind
    # İlk görüldüğü komut. Tek bir komuta bağlanamayan sorunda yoktur.
    source: SourceReference | None
    count: int = 1

    def __post_init__(self) -> None:
        require_type(self.kind, ContentIssueKind)
        require_type(self.source, SourceReference | None)

        if type(self.count) is not int or self.count < 1:
            raise DocumentValueError("Sorun sayısı en az 1 olmalıdır.")


@dataclass(frozen=True, slots=True)
class UnresolvedText:
    """Karakterlerinin sınırı veya yeri güvenle hesaplanamayan yazma komutu.

    Tahmini harf üretmek yerine komutun tamamı işaretlenir. Aynı satırdaki
    sonraki yazının yeri de bilinemez; yeni bir konum komutuna kadar onlar da
    burada yer alır."""

    source: SourceReference
    reasons: frozenset[EditabilityReason]

    def __post_init__(self) -> None:
        require_type(self.source, SourceReference)

        if type(self.reasons) is not frozenset or not self.reasons:
            raise DocumentValueError(
                "Çözülemeyen yazının en az bir nedeni olmalıdır."
            )

        for reason in self.reasons:
            require_type(reason, EditabilityReason)


@dataclass(frozen=True, slots=True)
class PageContent:
    """Her liste çizim sırasındadır. Türler arasındaki sıra
    `(*form_path, instruction)` karşılaştırılarak bulunur."""

    page: PageReference
    geometry: PageGeometry
    glyphs: tuple[Glyph, ...] = ()
    unresolved_text: tuple[UnresolvedText, ...] = ()
    images: tuple[ImageOccurrence, ...] = ()
    forms: tuple[FormOccurrence, ...] = ()
    issues: tuple[ContentIssue, ...] = ()

    def __post_init__(self) -> None:
        require_type(self.page, PageReference)
        require_type(self.geometry, PageGeometry)

        for name, expected in _ITEM_TYPES.items():
            items = getattr(self, name)

            if type(items) is not tuple:
                raise DocumentValueError("Sayfa içeriği demet olmalıdır.")

            for item in items:
                if type(item) is not expected:
                    require_type(item, expected)

                source = item.source

                # Okuyucunun bütün nesneleri aynı referansı paylaşır.
                if (
                    source is not None
                    and source.page is not self.page
                    and source.page != self.page
                ):
                    raise DocumentValueError("Nesne başka bir sayfaya ait.")

    @property
    def is_complete(self) -> bool:
        """Sayfanın bütün komutları anlaşıldı mı? Yanlışsa listeler sayfadaki
        her şeyi göstermeyebilir. Okunan ama çözülemeyen yazı bunu bozmaz; o
        `unresolved_text` içindedir."""
        return not self.issues


_ITEM_TYPES = {
    "glyphs": Glyph,
    "unresolved_text": UnresolvedText,
    "images": ImageOccurrence,
    "forms": FormOccurrence,
    "issues": ContentIssue,
}
