"""Oturumun arayüzde gösterilen hali."""

from dataclasses import dataclass

from pdf_reme.application.editing.new_text import PlacedText
from pdf_reme.application.editing.pages import PageId, PageKind, SessionPage
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.domain.document.refusal import DocumentRefusalReason


@dataclass(frozen=True)
class DocumentState:
    """Bir işlemden sonraki hal. Oturum yalnızca kendi iş parçacığında
    okunabildiği için arayüz bunu kullanır."""

    order: tuple[PageId, ...]
    pages: dict[PageId, SessionPage]
    # Yalnızca metin eklenmiş sayfalar.
    added_texts: dict[PageId, tuple[PlacedText, ...]]
    can_undo: bool
    can_redo: bool
    has_unsaved_changes: bool
    text_restriction: DocumentRefusalReason | None

    @property
    def page_count(self) -> int:
        return len(self.order)

    @property
    def can_read_text(self) -> bool:
        """İmzalı belgede metin değişmez ama aranır ve kopyalanır."""
        return self.text_restriction in (None, DocumentRefusalReason.SIGNED)

    def page_at(self, position: int) -> SessionPage:
        return self.pages[self.order[position]]


def read_state(
    session: EditingSession, previous: DocumentState | None = None
) -> DocumentState:
    """Değişmeyen sayfalar önceki haldeki nesneleriyle kalır: onlara bağlı
    çizim ve metin düzeni geçerliliğini korur."""
    known = previous.pages if previous else {}
    pages = {}
    added = {}

    for page_id in session.order:
        page = session.describe(page_id)
        pages[page_id] = known[page_id] if known.get(page_id) == page else page

        if placed := session.added_texts(page_id):
            added[page_id] = placed

    return DocumentState(
        order=session.order,
        pages=pages,
        added_texts=added,
        can_undo=session.can_undo,
        can_redo=session.can_redo,
        has_unsaved_changes=session.has_unsaved_changes,
        text_restriction=session.text_restriction,
    )


def position_note(page: SessionPage, position: int) -> tuple[str, str] | None:
    """Sayfanın kökenini anlatan metin anahtarı ve değeri; sayfa özgün yerinde
    duruyorsa None."""
    origin = page.origin

    if origin.kind is PageKind.BLANK:
        return "edit.origin.blank", ""

    if origin.kind is PageKind.ORIGINAL and origin.source_page == position + 1:
        return None

    return f"edit.origin.{origin.kind.value}", str(origin.source_page or "")
