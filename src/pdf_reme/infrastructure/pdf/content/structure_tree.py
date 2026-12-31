"""Etiket ağacındaki karşılık metinler (ISO 32000-1, 14.7 ve 14.9).

İşaretli içeriğin veya formun yapı elemanı ve ataları `/ActualText`, `/Alt`
veya `/E` taşıyabilir."""

from pikepdf import Array, Dictionary, NumberTree, Object

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.infrastructure.pdf.content.budget import ContentBudget
from pdf_reme.infrastructure.pdf.content.marked_content import (
    ALTERNATE_TEXT,
    NO_REASONS,
    PDF_OBJECT_ERRORS,
    UNREADABLE_MARK,
    has_alternate_text,
)

# Bir elemandan köke en çok bu kadar adım; döngü de burada biter.
_MAX_DEPTH = 100


class StructureTree:
    """Ağacı olmayan belgede karşılık metin de yoktur. Ağacı olup okunamayan
    işaret `UNSUPPORTED_STRUCTURE` alır."""

    def __init__(self, catalog: Object, budget: ContentBudget) -> None:
        self._budget = budget
        self._root = catalog.get("/StructTreeRoot")
        self._parents: NumberTree | None = None
        # Aynı ataları paylaşan elemanlar bir kez yürünür.
        self._chains: dict[tuple[int, int], frozenset[EditabilityReason]] = {}

    def content_reasons(
        self, container: Object, mcid: int
    ) -> frozenset[EditabilityReason]:
        """`container`, işareti taşıyan sayfa veya formdur."""
        if self._root is None:
            return NO_REASONS

        try:
            elements = self._entry(container, "/StructParents")

            if mcid < 0 or not isinstance(elements, Array):
                return UNREADABLE_MARK

            return self._chain(elements[mcid])
        except PDF_OBJECT_ERRORS:
            return UNREADABLE_MARK

    def object_reasons(self, form: Object) -> frozenset[EditabilityReason]:
        """`/StructParent` taşıyan, bütünüyle tek içerik sayılan form."""
        if self._root is None:
            return NO_REASONS

        try:
            return self._chain(self._entry(form, "/StructParent"))
        except PDF_OBJECT_ERRORS:
            return UNREADABLE_MARK

    def _entry(self, container: Object, key: str) -> object:
        """`/ParentTree` içindeki karşılık; bulunamazsa hata verir."""
        number = container.get(key)

        if type(number) is not int:
            raise LookupError(key)

        if self._parents is None:
            self._parents = NumberTree(
                self._root.ParentTree, auto_repair=False
            )

        return self._parents[number]

    def _chain(self, element: object) -> frozenset[EditabilityReason]:
        visited: list[tuple[tuple[int, int], bool]] = []
        found = NO_REASONS

        for _ in range(_MAX_DEPTH):
            if not isinstance(element, Dictionary):
                found = UNREADABLE_MARK
                break

            identity = element.objgen
            known = self._chains.get(identity)

            if known is not None:
                found = known
                break

            self._budget.work()
            visited.append((identity, has_alternate_text(element)))

            # Ağacın kökü.
            if "/ParentTree" in element:
                break

            element = element.get("/P")
        else:
            found = UNREADABLE_MARK

        for identity, is_alternate in reversed(visited):
            if is_alternate:
                found |= ALTERNATE_TEXT

            if identity[0]:
                self._chains[identity] = found

        return found
