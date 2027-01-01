"""Belgenin neden açılmadığı."""

from enum import Enum


class DocumentRefusalReason(str, Enum):
    """Teknik neden kodu; kullanıcıya gösterilecek metin arayüzdedir.

    Hangilerinin engel olduğuna belgeyi açan özellik karar verir: birleştirme
    imzalı belgeyi kabul eder, içerik düzenleme etmez."""

    ENCRYPTED = "encrypted"
    SIGNED = "signed"
    CORRUPT = "corrupt"
    TOO_LARGE = "too_large"
    CHANGED = "changed"
    # Belge sağlam olabilir; bir görseli güvenle çizilemez.
    UNDRAWABLE = "undrawable"


class DocumentRefusedError(Exception):
    """Bozuk PDF için yakalanan `ValueError` ve `RuntimeError` ailelerinden
    değildir; nedeni "hasarlı" ile karışmasın."""

    def __init__(self, reason: DocumentRefusalReason) -> None:
        super().__init__(reason.value)
        self.reason = reason
