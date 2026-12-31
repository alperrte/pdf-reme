"""Düzenleme oturumunun belgeyi değiştiren tarafa bakan arayüzü."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pdf_reme.application.editing.result import EditResult, FontPolicy
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.source import PageReference

CancelCheck = Callable[[], None]


class PageState(Protocol):
    """Sayfanın bir hali. İçeriğini yalnızca onu üreten taraf bilir."""


@dataclass(frozen=True, slots=True)
class AppliedEdit:
    before: PageState
    after: PageState
    result: EditResult


class DocumentEditor(Protocol):
    @property
    def page_count(self) -> int: ...

    def page_reference(self, index: int) -> PageReference:
        """Sayfanın güncel sürümü; sayfa yoksa IndexError."""

    def read_page(
        self, reference: PageReference, check_cancelled: CancelCheck
    ) -> PageContent: ...

    def replace_text(
        self,
        content: PageContent,
        selected: Sequence[int],
        text: str,
        policy: FontPolicy,
        check_cancelled: CancelCheck,
    ) -> AppliedEdit:
        """`selected`, `content.glyphs` içindeki yerlerdir, okuma sırasında.
        Değişiklik doğrulanamazsa EditRefusedError verir. Hatada ve iptalde
        sayfa ve sürümü önceki halindedir."""

    def restore(self, index: int, state: PageState) -> PageReference:
        """Doğrulanmış eski veya yeni bir hale döner; sürüm yine artar."""

    def restore_all(self) -> None:
        """Değişmiş bütün sayfalar kaynaktaki hallerine döner."""

    def save(self, target: Path, check_cancelled: CancelCheck) -> None:
        """Doğrulanmış yeni dosya. Hedef varsa FileExistsError; hatada ve
        iptalde hedefte dosya kalmaz."""

    def close(self) -> None: ...
