"""Modele giren değerlerin ortak denetimi.

Her tür kendi alanlarını kurulurken bir kez denetler. İçteki değişmez
modelin alanlarına yeniden bakılmaz; türünün doğru olması yeter. Reddedilen
değer iletiye yazılmaz: belgenin metni olabilir."""

import math
from types import UnionType


class DocumentValueError(ValueError):
    """Modelde yeri olmayan değer: sonsuz koordinat, tekil matrisin tersi,
    ters bayt aralığı gibi."""


def require_type(value: object, expected: type | UnionType) -> None:
    # Tam türü tutan değer, en sık görülen durumdur.
    if type(value) is not expected and not isinstance(value, expected):
        raise DocumentValueError(f"Beklenmeyen tür: {type(value).__name__}")


def finite_number(value: float) -> float:
    # Bir sayfada milyonlarca kez görülen olağan durum.
    if type(value) is float and math.isfinite(value):
        return value

    # float() metni, bayt dizisini ve mantıksal değeri de çevirir.
    if isinstance(value, bool) or not hasattr(value, "__float__"):
        raise DocumentValueError(f"Sayı değil: {type(value).__name__}")

    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise DocumentValueError("Sayı ondalığa çevrilemiyor.") from error

    if not math.isfinite(number):
        raise DocumentValueError(f"Sonlu olmayan sayı: {number}")

    return number


def require_index(value: int) -> None:
    """Sıfırdan başlayan sıra veya konum."""
    if type(value) is not int or value < 0:
        raise DocumentValueError("Sıra, sıfır veya pozitif bir tam sayı olmalıdır.")
