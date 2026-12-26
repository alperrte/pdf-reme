from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StructureCompressionResult:
    output_path: Path

    original_size_bytes: int
    output_size_bytes: int

    planned_image_count: int
    changed_image_count: int
    resized_image_count: int
    skipped_image_count: int
    unsupported_image_count: int

    # Atlananlardan nedeni belli olanlar.
    within_limits_image_count: int = 0
    no_gain_image_count: int = 0

    @property
    def saved_bytes(self) -> int:
        return max(
            0,
            self.original_size_bytes
            - self.output_size_bytes,
        )

    @property
    def savings_percent(self) -> float:
        if self.original_size_bytes <= 0:
            return 0.0

        return round(
            (
                self.saved_bytes
                / self.original_size_bytes
            )
            * 100,
            2,
        )