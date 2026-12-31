"""Uygulanan bir düzenlemenin arayüze bildirilen sonucu."""

from dataclasses import dataclass
from enum import Enum

from pdf_reme.domain.document.source import PageReference


class FontPolicy(Enum):
    """Özgün font yeni metni yazamıyorsa ne yapılacağı."""

    # Kullanıcıya sorulabilsin diye FONT_CHANGE_REQUIRED ile reddedilir.
    KEEP_ORIGINAL = "keep_original"
    ALLOW_SUBSTITUTE = "allow_substitute"


@dataclass(frozen=True, slots=True)
class EditResult:
    # Düzenlemeden sonraki sayfa; eski referanslar artık geçersizdir.
    page: PageReference
    original_font: str
    # Boşsa özgün font kullanıldı.
    substitute_fonts: tuple[str, ...]
    # Özgün yazı eğikti; yedek fontla dik yazıldı.
    lost_italic: bool
    # Yazı boyutuna oranla.
    old_width: float
    new_width: float
    # Aynı komutta, değişen yerden sonra gelen harfler yeni metinle kaydı.
    moved_following_text: bool
