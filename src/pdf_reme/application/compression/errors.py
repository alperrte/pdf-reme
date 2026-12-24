from enum import Enum


class CompressionErrorReason(str, Enum):
    OUTPUT_INVALID = "output_invalid"
    RASTER_UNAVAILABLE = "raster_unavailable"
    OUTPUT_LOCKED = "output_locked"
    DISK_FULL = "disk_full"
    PERMISSION_DENIED = "permission_denied"
    HARD_LINK_UNSUPPORTED = "hard_link_unsupported"
    OUTPUT_WRITE_FAILED = "output_write_failed"
    SOURCE_CORRUPT = "source_corrupt"
    SOURCE_ENCRYPTED = "source_encrypted"
    SOURCE_SIGNED = "source_signed"
    SOURCE_CHANGED = "source_changed"
    SOURCE_TOO_LARGE = "source_too_large"


class CompressionError(RuntimeError):
    def __init__(
        self,
        reason: CompressionErrorReason,
        message: str,
    ) -> None:
        super().__init__(message)
        self.reason = reason


class SourceRejectedError(CompressionError, ValueError):
    """Kaynak PDF sıkıştırılamaz; çağıranlar ValueError da bekler."""
