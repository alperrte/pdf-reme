"""Adların, geçerli `/Resources` sözlüğünde çözülmesi."""

from collections.abc import Hashable

from pikepdf import Dictionary, Object

from pdf_reme.domain.document.source import (
    FormPath,
    ObjectId,
    PageReference,
    ResourceCategory,
    ResourceReference,
)

COLOR_SPACES = "/ColorSpace"
_RESOURCES = "/Resources"


class ResourceScope:
    """Bir içerik akışının kullandığı tek kaynak sözlüğü. Ad yalnızca burada
    aranır: kendi sözlüğü olan formda bulunmayan ad, sayfanınkinden
    tamamlanmaz (ISO 32000-1, 7.8.3)."""

    def __init__(
        self,
        page: PageReference,
        owner: FormPath,
        key: Hashable,
        resources: Object | None,
    ) -> None:
        # Aynı formun bütün kullanımlarında aynı olan kimlik.
        self.key = key
        # Sözlüğün sahibi olan form; sayfanınkinde boştur.
        self.owner = owner
        self._page = page
        self._resources = resources
        self._found: dict[
            tuple[ResourceCategory, str],
            tuple[ResourceReference, Object] | None,
        ] = {}

    def category(self, name: str) -> Dictionary | None:
        value = (
            self._resources.get(name)
            if isinstance(self._resources, Dictionary)
            else None
        )

        return value if isinstance(value, Dictionary) else None

    def find(
        self, category: ResourceCategory, name: str
    ) -> tuple[ResourceReference, Object] | None:
        """Aynı ad için hep aynı referans nesnesi verilir."""
        key = category, name

        if key not in self._found:
            self._found[key] = self._look_up(category, name)

        return self._found[key]

    def _look_up(
        self, category: ResourceCategory, name: str
    ) -> tuple[ResourceReference, Object] | None:
        entries = self.category(category.value)
        value = None if entries is None else entries.get(name)

        if not isinstance(value, Object):
            return None

        return (
            ResourceReference(
                self._page, self.owner, category, name, object_id(value)
            ),
            value,
        )


def object_id(value: Object) -> ObjectId | None:
    number, generation = value.objgen

    return ObjectId(number, generation) if number else None


def form_scope(
    parent: ResourceScope,
    page: PageReference,
    path: FormPath,
    form: Object,
) -> ResourceScope:
    """Kendi sözlüğü olmayan eski tür form, çizildiği içeriğinkini
    kullanır."""
    if _RESOURCES not in form:
        return parent

    return ResourceScope(page, path, form.objgen, form.get(_RESOURCES))
