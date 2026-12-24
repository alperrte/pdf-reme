from enum import Enum


class CompressionErrorReason(str, Enum):
    OUTPUT_INVALID = "output_invalid"
    OUTPUT_LOCKED = "output_locked"
    DISK_FULL = "disk_full"
    PERMISSION_DENIED = "permission_denied"
    HARD_LINK_UNSUPPORTED = "hard_link_unsupported"
    OUTPUT_WRITE_FAILED = "output_write_failed"


class CompressionError(RuntimeError):
    def __init__(
        self,
        reason: CompressionErrorReason,
        message: str,
    ) -> None:
        super().__init__(message)
        self.reason = reason
