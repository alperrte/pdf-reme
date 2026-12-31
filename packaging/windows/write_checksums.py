"""Yayınlanacak Setup ve Portable paketleri için dist\\SHA256SUMS.txt yazar.

Uygulama içi güncelleme paketleri bu dosyayla doğrular. ISCC'den sonra
çalıştırılır.
"""

import hashlib
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_PROJECT_ROOT / "src"))

from pdf_reme.presentation.app_info import APP_NAME, APP_VERSION


def write_checksums(dist: Path, version: str) -> Path:
    prefix = f"{APP_NAME}-v{version}"
    lines = []

    for package in (
        dist / "installers" / f"{prefix}-Setup.exe",
        dist / f"{prefix}-Portable.zip",
    ):
        with package.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()

        lines.append(f"{digest}  {package.name}\n")

    target = dist / "SHA256SUMS.txt"
    target.write_text("".join(lines), encoding="ascii", newline="\n")

    return target


if __name__ == "__main__":
    print(write_checksums(_PROJECT_ROOT / "dist", APP_VERSION))
