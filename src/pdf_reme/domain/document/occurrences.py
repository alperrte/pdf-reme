"""Görsel ve formların sayfadaki kullanımları.

Kaynak bir kez saklanır, birçok yerde çizilebilir. Kullanıcı kaynağı değil
kullanımı seçer; kimliği `source` alanıdır. `resource` yalnızca kaynağın
paylaşılıp paylaşılmadığını ve kopyalanması gerekip gerekmediğini söyler."""

from dataclasses import dataclass

from pdf_reme.domain.document.geometry import Box, Matrix, Quad
from pdf_reme.domain.document.source import (
    FormPath,
    ResourceCategory,
    ResourceReference,
    SourceReference,
)

_UNIT_SQUARE = Box(0, 0, 1, 1)


@dataclass(frozen=True, slots=True)
class ImageOccurrence:
    source: SourceReference
    # Satır içi görselin (`BI … EI`) kaynağı yoktur.
    resource: ResourceReference | None
    # Birim kareden kullanıcı uzayına.
    matrix: Matrix

    def __post_init__(self) -> None:
        if self.resource is not None:
            self.resource.ensure_usable_from(
                self.source, ResourceCategory.XOBJECT
            )

    @property
    def quad(self) -> Quad:
        """Kırpma uygulanmamış yeri."""
        return _UNIT_SQUARE.transformed(self.matrix)


@dataclass(frozen=True, slots=True)
class FormOccurrence:
    source: SourceReference
    resource: ResourceReference
    # Formun kendi `/Matrix` değeri dahil, form uzayından kullanıcı uzayına.
    matrix: Matrix

    def __post_init__(self) -> None:
        self.resource.ensure_usable_from(self.source, ResourceCategory.XOBJECT)

    @property
    def content_path(self) -> FormPath:
        """Bu kullanımın içindeki komutların `form_path` değeri."""
        return (*self.source.form_path, self.source.instruction)
