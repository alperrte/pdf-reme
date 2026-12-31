"""İşaretli içerik (ISO 32000-1, 14.6): kopyalanan metnin ve katmanın, harfin
nasıl çizildiğinden bağımsız olan bilgisi."""

from dataclasses import dataclass

from pikepdf import Dictionary, PdfError

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.infrastructure.pdf.pypdf_errors import PDF_READ_ERRORS

# Bozuk nesneye erişirken çıkabilen hatalar.
PDF_OBJECT_ERRORS = (*PDF_READ_ERRORS, PdfError)
NO_REASONS: frozenset[EditabilityReason] = frozenset()
ALTERNATE_TEXT = frozenset({EditabilityReason.ALTERNATE_TEXT})
HIDDEN_LAYER = frozenset({EditabilityReason.HIDDEN_LAYER})
UNREADABLE_MARK = frozenset({EditabilityReason.UNSUPPORTED_STRUCTURE})
_ALTERNATE_TEXT_KEYS = ("/ActualText", "/Alt", "/E")
_INVALID_MCID = -1


@dataclass(frozen=True, slots=True)
class MarkProperties:
    """Özellik sözlüğünün okumada kullanılan kısmı; belge metni saklanmaz."""

    has_alternate_text: bool
    # Etiket ağacındaki sıra; geçersizse eksidir.
    mcid: int | None


def has_alternate_text(dictionary: Dictionary) -> bool:
    return any(key in dictionary for key in _ALTERNATE_TEXT_KEYS)


def read_mark_properties(properties: Dictionary) -> MarkProperties:
    mcid = properties.get("/MCID")

    if mcid is not None and (type(mcid) is not int or mcid < 0):
        mcid = _INVALID_MCID

    return MarkProperties(has_alternate_text(properties), mcid)


class MarkStack:
    """Bir içerik akışının açık işaretleri. Akış, onu çizen akışın işaretini
    kapatamaz; eşi olmayan `EMC` yok sayılır."""

    def __init__(self, inherited: frozenset[EditabilityReason]) -> None:
        self._open = [inherited]

    @property
    def reasons(self) -> frozenset[EditabilityReason]:
        return self._open[-1]

    def push(
        self, added: frozenset[EditabilityReason] = NO_REASONS
    ) -> None:
        current = self.reasons
        self._open.append(current if added <= current else current | added)

    def pop(self) -> None:
        if len(self._open) > 1:
            self._open.pop()
