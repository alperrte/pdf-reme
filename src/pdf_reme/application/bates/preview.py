from dataclasses import dataclass

from pdf_reme.application.bates.options import BatesFormat, BatesStyle


@dataclass(frozen=True)
class BatesPreviewRequest:
    # None: sayfa numaralanmıyor.
    number: int | None
    format: BatesFormat
    style: BatesStyle
