from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BatesOutcome:
    source_path: Path
    output_path: Path
    page_count: int
    numbered_count: int
    # Çakışma nedeniyle seçilenden başka konuma yazılanlar.
    moved_count: int
    first_text: str
    last_text: str
    original_size_bytes: int
    output_size_bytes: int
