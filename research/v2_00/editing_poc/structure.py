"""Etiketli belgede metnin yerine geçen veya onu anlatan yapı bilgileri.

Yapı ağacındaki /ActualText, kopyalama ve arama için sayfadaki metnin yerine
geçer. Sayfa değişip o eski kalırsa belge iki ayrı şey söyler."""

from contextlib import suppress

import pikepdf
from pikepdf import Dictionary, NumberTree

from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS

_MAX_DEPTH = 100
_TEXT_KEYS = ("/ActualText", "/Alt", "/E")
_UNREADABLE = (*PDF_OBJECT_ERRORS, LookupError, RuntimeError)


class UnreadableStructureError(ValueError):
    """İşaretli içeriğin yapı öğesi bulunamadı."""


def text_keys(properties: object) -> frozenset[str]:
    """Sözlükteki, metnin yerine geçen veya onu anlatan anahtarlar."""
    if not isinstance(properties, Dictionary):
        return frozenset()

    return frozenset(key for key in _TEXT_KEYS if key in properties)


class StructureTree:
    def __init__(self, pdf: pikepdf.Pdf) -> None:
        self._parents = None
        root = pdf.Root.get("/StructTreeRoot")
        self.exists = isinstance(root, Dictionary)

        if self.exists:
            with suppress(*_UNREADABLE):
                self._parents = NumberTree(root.ParentTree, auto_repair=False)

    def keys_over(
        self, container: pikepdf.Object, mcid: int | None
    ) -> frozenset[str]:
        """`container` içindeki `mcid` işaretli içeriğinin, None ise
        `container` formunun kendisinin yapı öğesinde ve üstündeki öğelerde
        bulunan anahtarlar."""
        key = "/StructParent" if mcid is None else "/StructParents"

        try:
            element = self._parents[int(container[key])]

            if mcid is not None:
                element = element[mcid] if mcid >= 0 else None
        except _UNREADABLE as error:
            raise UnreadableStructureError from error

        return self._keys_from(element)

    def _keys_from(self, element: object) -> frozenset[str]:
        keys: frozenset[str] = frozenset()

        for _ in range(_MAX_DEPTH):
            if not isinstance(element, Dictionary):
                raise UnreadableStructureError

            if "/ParentTree" in element:
                return keys

            keys |= text_keys(element)
            element = element.get("/P")

        raise UnreadableStructureError
