from collections.abc import Callable
from enum import Enum


class EnhancementStage(str, Enum):
    ENHANCING = "enhancing"
    SAVING = "saving"
    VALIDATING = "validating"
    PUBLISHING = "publishing"


# (aşama, işin bütününe göre 0-1 oran, işlenen sayfa; sayfa dışında 0)
EnhancementProgress = Callable[[EnhancementStage, float, int], None]
