from enum import Enum


class CompressionErrorReason(str, Enum):
    OUTPUT_INVALID = "output_invalid"


class CompressionError(RuntimeError):
    def __init__(
        self,
        reason: CompressionErrorReason,
        message: str,
    ) -> None:
        super().__init__(message)
        self.reason = reason
