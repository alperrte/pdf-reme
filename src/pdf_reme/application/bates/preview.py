from dataclasses import dataclass

from pdf_reme.application.bates.options import (
    BatesFormat,
    BatesPosition,
    BatesStyle,
)
from pdf_reme.application.enhancement.result import PreviewImage


@dataclass(frozen=True)
class BatesPreviewRequest:
    # None: sayfa numaralanmıyor.
    number: int | None
    format: BatesFormat
    style: BatesStyle


@dataclass(frozen=True)
class BatesPreviewResult:
    image: PreviewImage
    # Numaranın yazıldığı yer; None: sayfa numaralanmıyor.
    position: BatesPosition | None = None
    # Numara sayfadaki bir içeriğin üstüne geliyor.
    overlaps: bool = False
