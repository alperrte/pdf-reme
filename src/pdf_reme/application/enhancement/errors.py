from enum import Enum


class EnhancementErrorReason(str, Enum):
    # Seçilen sayfaların hiçbiri işlenemedi.
    NOTHING_TO_ENHANCE = "nothing_to_enhance"
    OUTPUT_INVALID = "output_invalid"


class EnhancementError(RuntimeError):
    def __init__(
        self,
        reason: EnhancementErrorReason,
        message: str,
    ) -> None:
        super().__init__(message)
        self.reason = reason
