"""Kararlı ve ön sürüm kanalları, yapay yayın listeleriyle."""

import hashlib
import json

import pytest

from pdf_reme.presentation.app_info import GITHUB_RELEASES_URL
from pdf_reme.presentation.runtime_paths import InstallationKind
from pdf_reme.presentation.update_checker import (
    STATUS_ERROR,
    STATUS_NO_RELEASE,
    STATUS_UP_TO_DATE,
    STATUS_UPDATE_AVAILABLE,
    PackageError,
    interpret_response,
)


def _names(version):
    return (
        f"PDF-REME-v{version}-Setup.exe",
        f"PDF-REME-v{version}-Portable.zip",
    )


def _release(version, **changes):
    tag = f"v{version}"

    return {
        "tag_name": tag,
        "draft": False,
        "prerelease": "-" in version,
        "html_url": f"{GITHUB_RELEASES_URL}/tag/{tag}",
        "assets": [
            {
                "name": name,
                "size": 1000,
                "digest": f"sha256:{hashlib.sha256(name.encode()).hexdigest()}",
                "browser_download_url": (
                    f"{GITHUB_RELEASES_URL}/download/{tag}/{name}"
                ),
            }
            for name in _names(version)
        ],
        **changes,
    }


def _check(
    releases,
    current,
    prereleases=None,
    kind=InstallationKind.INSTALLED,
):
    return interpret_response(
        200,
        json.dumps(releases).encode(),
        current=current,
        kind=kind,
        prereleases=prereleases,
    )


@pytest.mark.parametrize(
    ("current", "published", "offered", "side_by_side"),
    [
        ("2.0.0-alpha.1", "2.0.0-alpha.2", "2.0.0-alpha.2", False),
        ("2.0.0-alpha.2", "2.0.0-alpha.10", "2.0.0-alpha.10", False),
        ("2.0.0-alpha.10", "2.0.0-beta.1", "2.0.0-beta.1", False),
        ("2.0.0-alpha.1", "2.0.0-beta.1", "2.0.0-beta.1", False),
        ("2.0.0-alpha.2", "2.0.0-beta.1", "2.0.0-beta.1", False),
        ("2.0.0-beta.1", "2.0.0-beta.2", "2.0.0-beta.2", False),
        ("2.0.0-beta.2", "2.0.0-beta.10", "2.0.0-beta.10", False),
        ("2.0.0-beta.1", "2.0.0-rc.1", "2.0.0-rc.1", False),
        ("2.0.0-rc.1", "2.0.0", "2.0.0", True),
    ],
)
def test_preview_moves_forward(current, published, offered, side_by_side):
    releases = [_release("1.5.4"), _release(current), _release(published)]

    result = _check(releases, current)

    assert result.status == STATUS_UPDATE_AVAILABLE
    assert result.version == offered
    assert result.side_by_side is side_by_side
    assert [package.name for package in result.packages] == [
        _names(offered)[0]
    ]


def test_newest_release_wins_regardless_of_list_order():
    releases = [
        _release("2.0.0-alpha.10"),
        _release("2.0.0-alpha.2"),
        _release("1.5.4"),
    ]

    assert _check(releases, "2.0.0-alpha.1").version == "2.0.0-alpha.10"


def test_stable_channel_ignores_prereleases():
    result = _check(_release("2.0.0-alpha.1"), "1.5.4")

    assert result.status == STATUS_UP_TO_DATE
    assert result.version == "1.5.4"


@pytest.mark.parametrize(
    "kind", [InstallationKind.INSTALLED, InstallationKind.PORTABLE]
)
def test_opted_in_stable_gets_the_prerelease_side_by_side(kind):
    releases = [_release("2.0.0-alpha.1"), _release("1.5.4")]

    result = _check(releases, "1.5.4", prereleases=True, kind=kind)

    assert result.version == "2.0.0-alpha.1"
    assert result.side_by_side
    assert len(result.packages) == 1


def test_opted_in_stable_prefers_a_newer_stable_release():
    releases = [_release("2.0.0-alpha.1"), _release("1.5.5")]

    result = _check(releases, "1.5.4", prereleases=True)

    assert result.version == "1.5.5"
    assert not result.side_by_side


@pytest.mark.parametrize(
    "hidden",
    [
        _release("2.0.0-alpha.9", draft=True),
        # Etiketle 'prerelease' işareti çelişiyor.
        _release("2.0.0-alpha.9", prerelease=False),
        _release("3.0.0", prerelease=True),
        _release("2.0.0-nightly.1"),
        _release("2.0.0-alpha.9", tag_name="2.0.0-alpha.9"),
        "not a release",
    ],
)
def test_unusable_releases_are_skipped(hidden):
    result = _check([hidden, _release("2.0.0-alpha.2")], "2.0.0-alpha.1")

    assert result.version == "2.0.0-alpha.2"


def test_up_to_date_preview_reports_the_newest_release():
    result = _check([_release("2.0.0-alpha.1")], "2.0.0-alpha.2")

    assert result.status == STATUS_UP_TO_DATE
    assert result.version == "2.0.0-alpha.1"


def test_list_channel_without_releases_or_with_a_wrong_shape():
    assert _check([], "2.0.0-alpha.1").status == STATUS_NO_RELEASE
    wrong = _check(_release("2.0.0"), "2.0.0-alpha.1")
    assert wrong.status == STATUS_ERROR


@pytest.mark.parametrize(
    ("asset_changes", "error"),
    [
        ({"name": "PDF-REME-v2.0.0-Setup.exe"}, PackageError.MISSING),
        ({"digest": None}, PackageError.UNVERIFIED),
        ({"digest": "sha256:" + "0" * 63}, PackageError.UNVERIFIED),
    ],
)
def test_prerelease_packages_need_the_exact_name_and_a_checksum(
    asset_changes, error
):
    release = _release("2.0.0-alpha.2")
    release["assets"][0].update(asset_changes)

    result = _check([release], "2.0.0-alpha.1")

    assert result.packages == ()
    assert result.package_error is error
