"""Kararlı ve ön sürüm bilgisi belgelerde ve sitede aynı olmalıdır."""

import json
import re
from pathlib import Path

import pytest

from pdf_reme.presentation.app_info import APP_VERSION

_ROOT = Path(__file__).resolve().parents[2]
_REPOSITORY = "https://github.com/alperrte/pdf-reme"
_ANY_PREVIEW = re.compile(r"\d+\.\d+\.\d+-(?:alpha|beta|rc)\.\d+")
_ANY_VERSION = re.compile(r"\b\d+\.\d+\.\d+\b")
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
def test_only_published_previews_and_the_next_one_are_mentioned(path):
    mentioned = set(_ANY_PREVIEW.findall(_text(path)))
    published = {e["version"] for e in _release("history") if e.get("preview")}

    assert PREVIEW["version"] in mentioned
    assert mentioned <= published | {APP_VERSION}


@pytest.mark.parametrize("path", ["README.md", "README.en.md"])
def test_readme_links_only_the_latest_preview(path):
    linked = re.findall(r"/releases/(?:tag|download)/v([^/)\"\s]+)", _text(path))

    assert {v for v in linked if "-" in v} == {PREVIEW["version"]}


@pytest.mark.parametrize("path", _PAGES)
def test_an_unpublished_version_has_no_links(path):
    published = {entry["version"] for entry in _release("history")}
    linked = re.findall(r"/releases/(?:tag|download)/v([^/)\"\s]+)", _text(path))

    assert set(linked) <= published


@pytest.mark.parametrize("language", ["tr", "en"])
def test_site_explains_every_version_in_its_history(language):
    versions = [entry["version"] for entry in _release("history")]

    assert set(versions) <= set(_release(language)["history"]["versions"])


@pytest.mark.parametrize("language", ["tr", "en"])
def test_site_roadmap_lists_every_stable_version_in_order(language):
    stable = [e["version"] for e in _release("history") if not e.get("preview")]
    done = [v for v in _release(language)["roadmap"]["versions"] if v.get("done")]

    assert [version for entry in done for version, _ in entry["items"]] == stable


@pytest.mark.parametrize("path", ["README.md", "README.en.md"])
def test_readme_lists_every_published_version_in_order(path):
    rows = re.findall(r"^\| V(\d+\.\d+\.\d+\S*) \|", _text(path), re.MULTILINE)
    published = [entry["version"] for entry in _release("history")]

    assert rows[: len(published)] == published
    assert set(rows[len(published) :]) <= {APP_VERSION}


@pytest.mark.parametrize("path", ["README.md", "README.en.md"])
def test_readme_explains_the_stable_version(path):
    text = _text(path)

    assert f"\n## V{STABLE['version']}: " in text
    assert f"]({STABLE['notes']})" in text


@pytest.mark.parametrize("language", ["tr", "en"])
def test_no_site_heading_presents_an_older_version_as_current(language):
    copy = _release(language)
    sections = [copy[name] for name in copy if name not in ("history", "roadmap")]
    titles = [str(s["title"]) for s in sections if isinstance(s, dict) and "title" in s]

    for title in titles:
        assert set(_ANY_VERSION.findall(title)) <= {STABLE["version"]}


def test_both_site_languages_tell_the_same_versions():
    tr, en = _release("tr")["history"]["versions"], _release("en")["history"]["versions"]

    assert list(tr) == list(en)
    assert [len(v["items"]) for v in tr.values()] == [len(v["items"]) for v in en.values()]


def test_download_section_tells_what_the_stable_version_brings():
    """İndirme bölümü, son kararlı sürümün maddelerini sürüm geçmişinden alır."""
    assert "text.history.versions[release.version].items" in _text("website/src/page.mjs")
    for language in ("tr", "en"):
        assert "{version}" in _release(language)["download"]["news"]


def test_roadmap_document_names_the_published_preview():
    assert PREVIEW["notes"] in _text("docs/roadmap/v2.0.md")
