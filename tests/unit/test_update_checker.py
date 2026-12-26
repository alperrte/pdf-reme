import json
from datetime import datetime, timezone

import pytest

from pdf_reme.presentation.app_info import GITHUB_RELEASES_URL
from pdf_reme.presentation.runtime_paths import InstallationKind
from pdf_reme.presentation.update_checker import (
    STATUS_ERROR,
    STATUS_NO_RELEASE,
    STATUS_UP_TO_DATE,
    STATUS_UPDATE_AVAILABLE,
    interpret_response,
    is_newer,
    parse_version,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.2.3", (1, 2, 3)),
        ("v1.2.3", (1, 2, 3)),
        ("V2.0", (2, 0)),
        ("1.4.0-beta.1", (1, 4, 0)),
        ("1.2.10", (1, 2, 10)),
        ("  v3  ", (3,)),
        ("", ()),
        ("abc", ()),
    ],
)
def test_parse_version(text, expected):
    assert parse_version(text) == expected


@pytest.mark.parametrize(
    ("tag", "current", "expected"),
    [
        ("v1.0.1", "1.0.0", True),
        ("1.1.0", "1.0.9", True),
        ("v2.0.0", "1.9.9", True),
        # Sayısal karşılaştırma: 1.2.10 > 1.2.9 (metinsel değil).
        ("1.2.10", "1.2.9", True),
        ("v1.0.0", "1.0.0", False),
        ("0.9.9", "1.0.0", False),
        ("1.0", "1.0.0", False),
        ("", "1.0.0", False),
        ("nightly", "1.0.0", False),
    ],
)
def test_is_newer(tag, current, expected):
    assert is_newer(tag, current) is expected


def _body(tag, url=f"{GITHUB_RELEASES_URL}/tag/x"):
    return json.dumps({"tag_name": tag, "html_url": url}).encode("utf-8")


def test_interpret_update_available():
    result = interpret_response(200, _body("v1.5.0"), current="1.0.0")

    assert result.status == STATUS_UPDATE_AVAILABLE
    assert result.version == "1.5.0"
    assert result.url == f"{GITHUB_RELEASES_URL}/tag/x"


def test_interpret_up_to_date():
    result = interpret_response(200, _body("v1.0.0"), current="1.0.0")

    assert result.status == STATUS_UP_TO_DATE
    assert result.version == "1.0.0"


def test_interpret_falls_back_to_releases_page_without_html_url():
    body = json.dumps({"tag_name": "v3.0.0"}).encode("utf-8")

    result = interpret_response(200, body, current="1.0.0")

    assert result.status == STATUS_UPDATE_AVAILABLE
    assert result.url.startswith("https://github.com/")


def test_interpret_no_release_on_404():
    assert interpret_response(404, b"{}").status == STATUS_NO_RELEASE


@pytest.mark.parametrize("status_code", [None, 403, 500, 503])
def test_interpret_http_errors(status_code):
    assert interpret_response(status_code, b"{}").status == STATUS_ERROR


@pytest.mark.parametrize(
    "body",
    [b"", b"not json", b"[]", b"{}", json.dumps({"tag_name": None}).encode()],
)
def test_interpret_malformed_body(body):
    result = interpret_response(200, body, current="1.0.0")

    # Bozuk yanıt yeni sürüm gibi yorumlanmaz; hata ya da güncel sayılır.
    assert result.status in (STATUS_ERROR, STATUS_UP_TO_DATE)
    assert result.status != STATUS_UPDATE_AVAILABLE


_SETUP = "PDF-REME-v1.5.0-Setup.exe"
_PORTABLE = "PDF-REME-v1.5.0-Portable.zip"
_DIGEST = "sha256:" + "AB" * 32


def _download_url(name, tag="v1.5.0"):
    return f"{GITHUB_RELEASES_URL}/download/{tag}/{name}"


def _asset(name, **changes):
    return {
        "name": name,
        "size": 1000,
        "digest": _DIGEST,
        "browser_download_url": _download_url(name),
        **changes,
    }


def _release(assets=None, **changes):
    payload = {
        "tag_name": "v1.5.0",
        "html_url": f"{GITHUB_RELEASES_URL}/tag/v1.5.0",
        "published_at": "2026-12-26T10:00:00Z",
        "body": "- yenilik",
        "assets": [_asset(_SETUP), _asset(_PORTABLE)]
        if assets is None
        else assets,
        **changes,
    }
    return json.dumps(payload).encode("utf-8")


def _interpret(body, kind=InstallationKind.INSTALLED):
    return interpret_response(200, body, current="1.4.0", kind=kind)


@pytest.mark.parametrize(
    ("kind", "name", "is_setup"),
    [
        (InstallationKind.INSTALLED, _SETUP, True),
        (InstallationKind.PORTABLE, _PORTABLE, False),
    ],
)
def test_package_of_the_installation_kind(kind, name, is_setup):
    result = _interpret(_release(), kind)

    assert result.package.name == name
    assert result.package.url == _download_url(name)
    assert result.package.size == 1000
    assert result.package.sha256 == "ab" * 32
    assert result.package.is_setup is is_setup
    assert result.published == datetime(2026, 12, 26, 10, tzinfo=timezone.utc)
    assert result.notes == "- yenilik"


def test_source_checkout_has_no_package():
    result = _interpret(_release(), InstallationKind.SOURCE)

    assert result.status == STATUS_UPDATE_AVAILABLE
    assert result.package is None


@pytest.mark.parametrize(
    "asset",
    [
        _asset(
            _SETUP,
            browser_download_url=f"https://evil.example/{_SETUP}",
        ),
        _asset(
            _SETUP,
            browser_download_url=_download_url(_SETUP, tag="v1.4.0"),
        ),
        _asset("PDF-REME-v1.5.0-setup.exe"),
        _asset("PDF-REME-v1.4.0-Setup.exe"),
        _asset(_SETUP, digest=None),
        _asset(_SETUP, digest="sha1:" + "a" * 40),
        _asset(_SETUP, digest="sha256:" + "a" * 63),
        _asset(_SETUP, size=0),
        _asset(_SETUP, size=1024**3 + 1),
        _asset(_SETUP, size="1000"),
        _asset(_SETUP, size=True),
        "not an asset",
    ],
)
def test_unverifiable_asset_gives_no_package(asset):
    result = _interpret(_release([asset]))

    assert result.status == STATUS_UPDATE_AVAILABLE
    assert result.package is None


@pytest.mark.parametrize("tag", ["1.5.0", "v1.5", "v1.5.0-beta.1"])
def test_unexpected_tag_gives_no_package(tag):
    name = f"PDF-REME-{tag}-Setup.exe"
    asset = _asset(name, browser_download_url=_download_url(name, tag))

    assert _interpret(_release([asset], tag_name=tag)).package is None


@pytest.mark.parametrize("flag", ["draft", "prerelease"])
def test_draft_and_prerelease_are_not_offered(flag):
    result = _interpret(_release(**{flag: True}))

    assert result.status == STATUS_UP_TO_DATE


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/releases/tag/v1.5.0",
        f"{GITHUB_RELEASES_URL}-evil/tag/v1.5.0",
        None,
    ],
)
def test_foreign_release_page_is_replaced(url):
    assert _interpret(_release(html_url=url)).url == GITHUB_RELEASES_URL


def test_missing_or_malformed_optional_fields():
    result = _interpret(
        _release(assets={}, published_at="yesterday", body=None)
    )

    assert result.package is None
    assert result.published is None
    assert result.notes == ""
