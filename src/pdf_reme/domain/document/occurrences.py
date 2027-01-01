"""Görsel ve formların sayfadaki kullanımları.

Kaynak bir kez saklanır, birçok yerde çizilebilir. Kullanıcı kaynağı değil
kullanımı seçer; kimliği `source` alanıdır. `resource` yalnızca kaynağın
paylaşılıp paylaşılmadığını ve kopyalanması gerekip gerekmediğini söyler."""

from dataclasses import dataclass

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Box, Matrix, Quad
from pdf_reme.domain.document.source import (
    FormPath,
    ResourceCategory,
    ResourceReference,
    SourceReference,
)
from pdf_reme.domain.document.text import Color, Unresolved
from pdf_reme.domain.document.values import require_type

_UNIT_SQUARE = Box(0, 0, 1, 1)


@dataclass(frozen=True, slots=True)
class ImageOccurrence:
    source: SourceReference
    # Satır içi görselin (`BI … EI`) kaynağı yoktur.
    resource: ResourceReference | None
    # Birim kareden kullanıcı uzayına.
    matrix: Matrix
    # Bir kırpma alanı geçerli: görselin tamamı görünmeyebilir.
    is_clipped: bool = False
    # Önceki içerik anlaşılamadı: yeri yanlış olabilir, hatta komut başka bir
    # verinin parçası olabilir.
    is_doubtful: bool = False
    # Kapalı katman gibi, görselin sayfada görünmesini engelleyenler.
    reasons: frozenset[EditabilityReason] = frozenset()
    # Yumuşak maskeyle, saydam veya başka bir karıştırma kipiyle çiziliyor.
    is_blended: bool = False
    # Maskenin yeri görselinkinden ayrıdır: görsel taşınınca yerinde kalır.
    has_soft_mask_state: bool = False
    # Şablon görselin (`ImageMask`) boyandığı renk.
    color: Color | Unresolved = Unresolved.UNKNOWN

    def __post_init__(self) -> None:
        require_type(self.source, SourceReference)
        require_type(self.resource, ResourceReference | None)
        require_type(self.matrix, Matrix)
        require_type(self.is_clipped, bool)
        require_type(self.is_doubtful, bool)
        require_type(self.is_blended, bool)
        require_type(self.has_soft_mask_state, bool)
        require_type(self.color, Color | Unresolved)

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
    # `ImageOccurrence.is_doubtful` ile aynı.
    is_doubtful: bool = False

    def __post_init__(self) -> None:
        require_type(self.source, SourceReference)
        require_type(self.resource, ResourceReference)
        require_type(self.matrix, Matrix)
        require_type(self.is_doubtful, bool)
        self.resource.ensure_usable_from(self.source, ResourceCategory.XOBJECT)

    @property
    def content_path(self) -> FormPath:
        """Bu kullanımın içindeki komutların `form_path` değeri."""
        return (*self.source.form_path, self.source.instruction)
