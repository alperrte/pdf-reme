"""Güvenilmeyen bir sayfanın harcayabileceği iş ve bellek."""

from collections.abc import Callable
from dataclasses import dataclass

# İki iptal denetimi arasındaki iş. Denetim ucuzdur ama harf başına
# yapılacak kadar değil.
_UNITS_PER_CHECK = 1000


class ContentLimitError(Exception):
    """Okuma sınırı aşıldı. Bozuk PDF hatalarıyla birlikte yutulmasın diye
    onların ailesinden değildir."""


@dataclass(frozen=True, slots=True)
class ContentLimits:
    """Bir sayfanın, içindeki formlar dahil toplam sınırları. Aynı formun her
    kullanımı yeniden sayılır."""

    # Açılmış içerik ve ToUnicode akışları. Bir dizinin elemanları okunurken
    # bayt başına yaklaşık 60 bayt tutar; bu sınır en kötü sayfayı 1 GiB
    # altında bırakır.
    content_bytes: int = 16 * 1024 * 1024
    instructions: int = 2_000_000
    # Satır içi görsellerin, yalnızca sonu doğrulansın diye açılıp atılan
    # verisi. Bellek tutmaz; süreyi sınırlar. 600 dpi renkli bir A4 sayfası
    # yaklaşık 100 MiB'dir.
    inline_image_bytes: int = 256 * 1024 * 1024
    # Harf, çözülemeyen yazı ve görsel toplamı.
    objects: int = 200_000
    forms: int = 2_000
    form_depth: int = 20
    state_depth: int = 1_000
    # Font tablolarındaki girdiler ve açılmış tek bir ToUnicode akışı.
    font_entries: int = 500_000
    font_map_bytes: int = 4 * 1024 * 1024
    # Açılmış gömülü font programlarının toplamı. Aşılınca sayfa değil,
    # yalnızca programa dayanan bilgi okunamaz.
    font_program_bytes: int = 32 * 1024 * 1024


class ContentBudget:
    """Harcananı sayar, sınır aşılınca ContentLimitError verir ve arada iptal
    isteğini yoklar."""

    def __init__(
        self, limits: ContentLimits, check_cancelled: Callable[[], None]
    ) -> None:
        self.limits = limits
        self._check_cancelled = check_cancelled
        self._spent = dict.fromkeys(_COUNTED, 0)
        self._until_check = 0

    def spend(self, name: str, amount: int = 1) -> None:
        """`name`, `ContentLimits` alanlarından biridir."""
        self._spent[name] += amount

        if self._spent[name] > getattr(self.limits, name):
            raise ContentLimitError(name)

        self.work(amount)

    def work(self, amount: int = 1) -> None:
        """Kendi sınırı olmayan iş; yalnızca iptal yoklanır."""
        self._until_check -= amount

        if self._until_check <= 0:
            self._until_check = _UNITS_PER_CHECK
            self._check_cancelled()

    def remaining(self, name: str) -> int:
        return getattr(self.limits, name) - self._spent[name]

    def ensure_depth(self, name: str, depth: int) -> None:
        if depth > getattr(self.limits, name):
            raise ContentLimitError(name)


_COUNTED = (
    "content_bytes",
    "instructions",
    "inline_image_bytes",
    "objects",
    "forms",
    "font_entries",
    "font_program_bytes",
)
