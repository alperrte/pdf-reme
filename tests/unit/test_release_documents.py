"""Kararlı ve ön sürüm bilgisi belgelerde ve sitede aynı olmalıdır."""

import json
import re
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_REPOSITORY = "https://github.com/alperrte/pdf-reme"
_ANY_PREVIEW = re.compile(r"\d+\.\d+\.\d+-(?:alpha|beta|rc)\.\d+")
_PAGES = ("README.md", "README.en.md", "website/content/tr.json", "website/content/en.json")


def _text(path: str) -> str:
    return (_ROOT / path).read_text(encoding="utf-8")


def _release(channel: str) -> dict:
    return json.loads(_text(f"website/content/{channel}.json"))


STABLE, PREVIEW = _release("release"), _release("preview")


@pytest.mark.parametrize("release", [STABLE, PREVIEW], ids=["stable", "preview"])
def test_site_links_belong_to_the_version(release):
    version = release["version"]
    files = f"{_REPOSITORY}/releases/download/v{version}"

    assert release["setup"]["url"] == f"{files}/PDF-REME-v{version}-Setup.exe"
    assert release["portable"]["url"] == f"{files}/PDF-REME-v{version}-Portable.zip"
    assert release["checksums"] == f"{files}/SHA256SUMS.txt"
    assert release["notes"] == f"{_REPOSITORY}/releases/tag/v{version}"


@pytest.mark.parametrize("release", [STABLE, PREVIEW], ids=["stable", "preview"])
def test_version_is_in_the_changelog_and_the_site_history(release):
    version, date = release["version"], release["date"]
    history = {entry["version"]: entry for entry in _release("history")}

    assert f"## [{version}] - {date}\n" in _text("CHANGELOG.md")
    assert history[version]["date"] == date
    assert history[version]["setupSize"] == release["setup"]["size"]
    assert history[version].get("preview", False) == ("-" in version)
    assert (_ROOT / f"docs/release-notes/v{version}.md").is_file()


@pytest.mark.parametrize("path", ["README.md", "README.en.md"])
def test_readme_names_both_versions_and_links_the_preview(path):
    text = _text(path)

    assert f"[V{STABLE['version']}]({_REPOSITORY}/releases/latest)" in text
    assert f"[V{PREVIEW['version']}]({PREVIEW['notes']})" in text
    assert f"badge/{'preview' if path.endswith('en.md') else '%C3%B6n%20s%C3%BCr%C3%BCm'}-v" in text
    assert f"-v{PREVIEW['version'].replace('-', '--')}-" in text
    for url in (PREVIEW["setup"]["url"], PREVIEW["portable"]["url"], PREVIEW["checksums"]):
        assert f"]({url})" in text


@pytest.mark.parametrize("path", _PAGES)
def test_no_other_preview_version_is_mentioned(path):
    assert set(_ANY_PREVIEW.findall(_text(path))) == {PREVIEW["version"]}


@pytest.mark.parametrize("language", ["tr", "en"])
def test_site_explains_every_version_in_its_history(language):
    versions = [entry["version"] for entry in _release("history")]

    assert set(versions) <= set(_release(language)["history"]["versions"])


def test_roadmap_document_names_the_published_preview():
    assert PREVIEW["notes"] in _text("docs/roadmap/v2.0.md")
