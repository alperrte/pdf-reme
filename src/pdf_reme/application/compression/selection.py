"""Sıkıştırma adayları arasından yayınlanacak olanı seçer."""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

# Daha küçük bir kazanç, dosyayı değiştirmeye değmez.
MIN_SAVINGS_RATIO = 0.01
# Raster metni görüntüye çevirir; bedeli ancak belirgin farkla ödenir.
RASTER_MIN_ADVANTAGE_RATIO = 0.10


class OriginalPreservedReason(str, Enum):
    ALREADY_WITHIN_TARGET = "already_within_target"
    NO_SIGNIFICANT_GAIN = "no_significant_gain"
    NO_VALID_CANDIDATE = "no_valid_candidate"


@dataclass(frozen=True)
class CompressionCandidate:
    path: Path
    size_bytes: int
    # 0 en az kayıp demektir.
    severity: float = 0.0
    rasterized: bool = False


def is_within_target(
    size_bytes: int,
    target_size: int | None,
) -> bool:
    """Hedef yoksa False. Kaynak için True ise sıkıştırma başlatılmaz."""
    return target_size is not None and size_bytes <= target_size


def select_candidate(
    original_size: int,
    candidates: Iterable[CompressionCandidate],
    target_size: int | None = None,
) -> CompressionCandidate | None:
    """Yayınlanacak adayı döner; None ise orijinal korunur."""
    source_reaches = is_within_target(original_size, target_size)
    eligible = [
        candidate
        for candidate in candidates
        if candidate.size_bytes < original_size
        and (
            _savings_ratio(original_size, candidate.size_bytes)
            >= MIN_SAVINGS_RATIO
            or (
                not source_reaches
                and is_within_target(candidate.size_bytes, target_size)
            )
        )
    ]
    reaching = [
        candidate
        for candidate in eligible
        if is_within_target(candidate.size_bytes, target_size)
    ]

    if reaching or target_size is None:
        return min(reaching or eligible, key=_loss_order, default=None)

    return _closest_to_target(eligible)


def _closest_to_target(
    candidates: list[CompressionCandidate],
) -> CompressionCandidate | None:
    plain = min(
        (item for item in candidates if not item.rasterized),
        key=_size_order,
        default=None,
    )
    raster = min(
        (item for item in candidates if item.rasterized),
        key=_size_order,
        default=None,
    )

    if plain is None or (
        raster is not None
        and _savings_ratio(plain.size_bytes, raster.size_bytes)
        >= RASTER_MIN_ADVANTAGE_RATIO
    ):
        return raster

    return plain


def _savings_ratio(
    reference_size: int,
    size: int,
) -> float:
    # Oran olarak karşılaştırmak, tam eşikteki yuvarlama hatasını önler.
    return (reference_size - size) / reference_size


def _loss_order(
    candidate: CompressionCandidate,
) -> tuple[bool, float, int]:
    return candidate.rasterized, candidate.severity, candidate.size_bytes


def _size_order(
    candidate: CompressionCandidate,
) -> tuple[int, float]:
    return candidate.size_bytes, candidate.severity
