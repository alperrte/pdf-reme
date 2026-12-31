"""Fontun, yerine geçecek fontu seçmeye yarayan görünüşü."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FontStyle:
    # Alt küme etiketi olmadan; belgede yoksa boştur.
    name: str = ""
    is_serif: bool = False
    is_fixed_pitch: bool = False
    is_bold: bool = False
    is_italic: bool = False
