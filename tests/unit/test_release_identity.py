"""Sürüm sıralaması, kurulum kimliği ve paketleme değerleri."""

import runpy
from dataclasses import astuple
from pathlib import Path

import pytest

from pdf_reme.presentation.app_info import APP_VERSION
from pdf_reme.presentation.update_checker import parse_checksums
from pdf_reme.shared import app_identity, semver
from pdf_reme.shared.paths import app_paths

PACKAGING = Path(__file__).resolve().parents[2] / "packaging" / "windows"
ORDERED = (
    "1.5.4",
    "2.0.0-alpha.1",
    "2.0.0-alpha.2",
    "2.0.0-alpha.10",
    "2.0.0-beta.1",
    "2.0.0-rc.1",
    "2.0.0",
    "2.0.1-alpha.1",
)


def test_versions_are_ordered():
    versions = [semver.require(text) for text in ORDERED]

    assert sorted(versions[1::2] + versions[::2]) == versions
    assert [str(version) for version in versions] == list(ORDERED)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "v1.0.0",
        "1.0",
        "1.0.0.1",
        "01.0.0",
        "1.0.0\n",
        "1.0.0-alpha",
        "1.0.0-alpha.01",
        "1.0.0-Alpha.1",
        "1.0.0-gamma.1",
        "1.0.0-alpha.10000",
        "\u0661.0.0",
    ],
)
def test_invalid_versions_are_ignored(text):
    assert semver.parse(text) is None

    with pytest.raises(ValueError):
        semver.require(text)


def test_windows_file_version_keeps_the_order():
    numbers = [semver.require(text).windows_file_version for text in ORDERED]

    assert numbers == sorted(numbers)
    assert len(set(numbers)) == len(numbers)
    assert all(0 <= part <= 0xFFFF for number in numbers for part in number)
    assert semver.require("2.0.0-alpha.1").windows_file_version == (
        2,
        0,
        0,
        10001,
    )


def test_stable_identity_is_unchanged():
    # Yayımlanmış kurulumlar bu değerlere bağlıdır.
    assert astuple(app_identity.STABLE) == (
        "PDF-REME",
        "PDF-REME.DesktopApp",
        "PDF-REME-Setup-Installing",
        "PDF-REME-Update-Waiting",
        "6F0B7C52-3D1A-4E0F-9B6A-8C2E5A41D7F3",
    )


def test_every_identity_value_is_separate():
    for stable, preview in zip(
        astuple(app_identity.STABLE), astuple(app_identity.PREVIEW)
    ):
        assert stable != preview


@pytest.mark.parametrize(
    ("version", "identity"),
    [
        ("1.5.4", app_identity.STABLE),
        ("2.0.0-alpha.1", app_identity.PREVIEW),
        ("2.0.0-beta.1", app_identity.PREVIEW),
        ("2.0.0-rc.1", app_identity.PREVIEW),
        ("2.0.0", app_identity.STABLE),
    ],
)
def test_identity_follows_the_version(version, identity):
    assert app_identity.identity_for(version) is identity


def test_data_folders_of_the_editions_are_separate(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    folders = []

    for identity in (app_identity.STABLE, app_identity.PREVIEW):
        monkeypatch.setattr(app_paths, "IDENTITY", identity)
        paths = app_paths.AppPaths()
        folders.append((paths.data_dir, paths.database_file, paths.cache_dir))

    assert folders[0][0] == tmp_path / "Documents" / "PDF-REME"
    assert folders[1][0] == tmp_path / "Documents" / "PDF-REME Preview"
    assert not set(folders[0]) & set(folders[1])


def _script(name):
    return runpy.run_path(str(PACKAGING / name))


def _defines(version):
    lines = _script("write_iss_defines.py")["iss_defines"](version)

    return dict(
        line.removeprefix("#define ").split(" ", 1)
        for line in lines.splitlines()
    )


def test_installer_values_follow_the_version():
    preview = _defines("2.0.0-alpha.1")
    stable = _defines("2.0.0")

    assert preview["AppVersion"] == '"2.0.0-alpha.1"'
    assert preview["NumericVersion"] == '"2.0.0.10001"'
    assert preview["AppName"] == '"PDF-REME Preview"'
    assert stable["AppName"] == '"PDF-REME"'
    assert stable["NumericVersion"] == '"2.0.0.40000"'
    assert stable["AppGuid"] == f'"{app_identity.STABLE.installer_guid}"'
    assert preview["OtherAppGuid"] == stable["AppGuid"]
    assert stable["OtherAppGuid"] == preview["AppGuid"]


def test_installer_uses_only_defined_values():
    script = (PACKAGING / "PDF-REME.iss").read_text(encoding="utf-8-sig")
    defines = _defines(APP_VERSION)

    for name in defines:
        assert f"{{#{name}}}" in script, name

    for identity in (app_identity.STABLE, app_identity.PREVIEW):
        assert identity.installer_guid not in script


def test_release_checksums_cover_both_packages(tmp_path):
    version = "2.0.0-alpha.1"
    setup = tmp_path / "installers" / f"PDF-REME-v{version}-Setup.exe"
    portable = tmp_path / f"PDF-REME-v{version}-Portable.zip"
    setup.parent.mkdir()
    setup.write_bytes(b"setup")
    portable.write_bytes(b"portable")

    target = _script("write_checksums.py")["write_checksums"](
        tmp_path, version
    )

    assert target == tmp_path / "SHA256SUMS.txt"
    listed = parse_checksums(target.read_bytes())
    assert set(listed) == {setup.name, portable.name}
    assert all(len(hashes) == 1 for hashes in listed.values())
