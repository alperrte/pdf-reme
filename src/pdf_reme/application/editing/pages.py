"""Oturumdaki sayfaların kimliği, kökeni ve sayfa işlemlerinin sonucu."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from pdf_reme.domain.document.page_geometry import PageGeometry
from pdf_reme.domain.document.source import PageReference

# Oturum boyunca değişmeyen sayfa numarası; sıra değildir. Kaynak sayfalar
# 0..n-1, sonradan eklenenler n, n+1, ... olur; numara yeniden kullanılmaz.
PageId = int


class PageKind(Enum):
    ORIGINAL = "original"
    BLANK = "blank"
    INSERTED = "inserted"
    DUPLICATE = "duplicate"


@dataclass(frozen=True, slots=True)
class PageOrigin:
    kind: PageKind
    # Alındığı belgedeki 1 tabanlı sayfa numarası; boş sayfada yoktur.
    source_page: int | None = None
    # Yalnızca başka PDF'ten eklenen sayfada dosya adı.
    source_name: str = ""


@dataclass(frozen=True, slots=True)
class RenderSource:
    """Sayfanın çizileceği dosya ve o dosyadaki sırası."""

    path: Path
    index: int


@dataclass(frozen=True, slots=True)
class SessionPage:
    id: PageId
    origin: PageOrigin
    reference: PageReference
    geometry: PageGeometry
    # Oturuma girdiği halinden farklı mı?
    is_changed: bool
    # Sayfa bir dosyada bu haliyle duruyorsa o dosya; değilse None'dır ve
    # `EditingSession.render_source` ile hazırlatılır.
    source: RenderSource | None


@dataclass(frozen=True, slots=True)
class HistoryStep:
    """Geri alınan veya yinelenen adım."""

    pages: tuple[PageId, ...]
    order_changed: bool


class PageEditReason(str, Enum):
    """Teknik neden kodu; kullanıcıya gösterilecek metin arayüzdedir."""

    NO_PAGES = "no_pages"
    UNKNOWN_PAGE = "unknown_page"
    ALL_PAGES = "all_pages"
    INVALID_POSITION = "invalid_position"
    INVALID_ANGLE = "invalid_angle"
    # Sayfaları eklenecek PDF.
    SOURCE_ENCRYPTED = "source_encrypted"
    SOURCE_UNREADABLE = "source_unreadable"
    SOURCE_PAGE = "source_page"


class PageEditError(Exception):
    """Sayfa işlemi yapılmadı; belge ve geçmiş önceki halindedir."""

    def __init__(self, reason: PageEditReason) -> None:
        super().__init__(reason.value)
        self.reason = reason
