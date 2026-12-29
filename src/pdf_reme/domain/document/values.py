"""Modele giren sayıların ortak denetimi."""

import math


class DocumentValueError(ValueError):
    """Modelde yeri olmayan değer: sonsuz koordinat, tekil matrisin tersi,
    ters bayt aralığı gibi."""


def finite_number(value: float) -> float:
    # float("3.5") de çalışır; metin koordinat değildir.
    if isinstance(value, (str, bytes)):
        raise DocumentValueError(f"Sayı değil: {value!r}")

    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise DocumentValueError(f"Sayı değil: {value!r}") from error

    if not math.isfinite(number):
        raise DocumentValueError(f"Sonlu olmayan sayı: {number}")

    return number


def require_index(value: int) -> None:
    """Sıfırdan başlayan sıra veya konum."""
    if type(value) is not int or value < 0:
        raise DocumentValueError(f"Geçersiz sıra: {value!r}")
