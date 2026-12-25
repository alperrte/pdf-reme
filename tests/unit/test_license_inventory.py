"""Lisans envanteri, pakete giren kitaplıklarla ve yazı tipleriyle uyumlu kalır."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FONTS_DIR = ROOT / "src/pdf_reme/resources/fonts"
NOT_PACKAGED = {"alembic", "pytest", "pytest-qt", "pytest-cov", "ruff"}


def _packaged_requirements() -> list[tuple[str, str]]:
    pins = re.findall(
        r"^([\w-]+)==(\S+)$",
        (ROOT / "requirements.txt").read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    return [(name, version) for name, version in pins if name not in NOT_PACKAGED]


@pytest.mark.parametrize(("name", "version"), _packaged_requirements())
def test_packaged_library_is_listed_with_its_version(name: str, version: str) -> None:
    inventory = (ROOT / "docs/licenses.md").read_text(encoding="utf-8")
    notices = (ROOT / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")

    rows = [line for line in inventory.splitlines() if line.startswith(f"| [{name}")]

    assert len(rows) == 1
    assert f"| {version} |" in rows[0]
    assert name.lower() in notices.lower()


@pytest.mark.parametrize(
    ("font_prefix", "license_file"),
    [
        ("Liberation", "LICENSE"),
        ("PlusJakartaSans", "PlusJakartaSans-LICENSE.txt"),
        ("NotoSans", "fallback/NotoSans-LICENSE.txt"),
        ("DroidSansFallback", "fallback/DroidSansFallback-LICENSE.txt"),
    ],
)
def test_bundled_font_ships_with_its_license(font_prefix: str, license_file: str) -> None:
    assert any(FONTS_DIR.rglob(f"{font_prefix}*.ttf"))
    assert (FONTS_DIR / license_file).stat().st_size > 1000


def test_no_font_without_a_known_license() -> None:
    known = ("Liberation", "PlusJakartaSans", "NotoSans", "DroidSansFallback")

    unknown = [font.name for font in FONTS_DIR.rglob("*.ttf") if not font.name.startswith(known)]

    assert unknown == []
