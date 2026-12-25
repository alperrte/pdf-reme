from enum import Enum


class BatesErrorReason(str, Enum):
    NOTHING_TO_NUMBER = "nothing_to_number"
    # Yazı tipi ön ek veya son ekteki bir karakteri içermiyor.
    UNSUPPORTED_CHARACTER = "unsupported_character"
    OUTPUT_INVALID = "output_invalid"


class BatesError(RuntimeError):
    def __init__(self, reason: BatesErrorReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason
