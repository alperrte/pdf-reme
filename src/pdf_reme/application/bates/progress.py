from collections.abc import Callable
from enum import Enum


class BatesStage(str, Enum):
    NUMBERING = "numbering"
    SAVING = "saving"
    VALIDATING = "validating"


# (aşama, belgenin bütününe göre 0-1 oran)
BatesProgress = Callable[[BatesStage, float], None]
