"""`X.Y.Z[-alpha.N|beta.N|rc.N]` sürümlerinin ayrıştırılması ve sıralanması."""

import re
from dataclasses import dataclass
from enum import IntEnum


class Stage(IntEnum):
    ALPHA = 1
    BETA = 2
    RC = 3
    STABLE = 4


# Sayı uzunluğu sınırlıdır: ön sürüm numarası Windows dosya sürümüne sığmalıdır.
_NUMBER = r"(0|[1-9]\d{0,3})"
_PATTERN = re.compile(
    rf"{_NUMBER}\.{_NUMBER}\.{_NUMBER}(?:-(alpha|beta|rc)\.{_NUMBER})?",
    re.ASCII,
)
# Dosya sürümünün dördüncü alanında her aşamaya ayrılan aralık.
_STAGE_SPAN = 10_000


@dataclass(frozen=True, order=True)
class Version:
    """Alan sırası sıralama sırasıdır: 2.0.0-rc.1 < 2.0.0."""

    major: int
    minor: int
    patch: int
    stage: Stage = Stage.STABLE
    number: int = 0

    @property
    def is_prerelease(self) -> bool:
        return self.stage is not Stage.STABLE

    @property
    def windows_file_version(self) -> tuple[int, int, int, int]:
        """Dört sayılı dosya sürümü: alpha.N -> 10000+N, beta.N -> 20000+N,
        rc.N -> 30000+N, kararlı -> 40000; kararlı sürüm ön sürümlerinden
        büyüktür."""
        return (
            self.major,
            self.minor,
            self.patch,
            self.stage * _STAGE_SPAN + self.number,
        )

    def __str__(self) -> str:
        core = f"{self.major}.{self.minor}.{self.patch}"

        if not self.is_prerelease:
            return core

        return f"{core}-{self.stage.name.lower()}.{self.number}"


def parse(text: str) -> Version | None:
    """Tanınmayan sürüm dizesi için None."""
    match = _PATTERN.fullmatch(text)

    if match is None:
        return None

    major, minor, patch, stage, number = match.groups()
    core = (int(major), int(minor), int(patch))

    if stage is None:
        return Version(*core)

    return Version(*core, Stage[stage.upper()], int(number))


def require(text: str) -> Version:
    """Uygulamanın kendi sürümü gibi, geçerli olması zorunlu dizeler için."""
    version = parse(text)

    if version is None:
        raise ValueError(f"Geçersiz sürüm: {text!r}")

    return version
