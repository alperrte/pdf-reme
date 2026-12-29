"""Kütüphaneye yazılan dosyaların adları."""

import pytest

from pdf_reme.infrastructure.filesystem.file_names import (
    checked_file_name,
    unique_path,
)

WINDOWS_MAX_PATH = 259


@pytest.mark.parametrize(
    "name",
    [
        "rapor",
        " rapor ",
        "Ölçüm [1]",
        "a.b.c",
        "請求書",
        "%d {x}",
        "Örnek A.Ş.",
        "devamı...",
    ],
)
def test_usable_names_are_kept(name):
    assert checked_file_name(name) == name.strip()


@pytest.mark.parametrize(
    "name",
    [
        "",
        "  ",
        "..",
        ".",
        "../x",
        "a\\b",
        "C:/x",
        "gizli:akış",
        "soru?",
        "yıldız*",
        'tır"nak',
        "a<b",
        "a|b",
        "satır\nsonu",
        "CON",
        "nul.pdf",
        "com1",
        "CON.",
        "nul .pdf",
    ],
)
def test_names_windows_cannot_store_are_rejected(name):
    with pytest.raises(ValueError, match="[Dd]osya adı"):
        checked_file_name(name)


def test_existing_file_gets_another_name(tmp_path):
    (tmp_path / "rapor.pdf").write_bytes(b"ilk")

    path = unique_path(tmp_path, "rapor.pdf")

    assert path.name.startswith("rapor_")
    assert path.suffix == ".pdf"
    assert not path.exists()


def test_long_names_fit_the_windows_path_limit(tmp_path):
    name = "ç" * 250 + ".pdf"
    first = unique_path(tmp_path, name)
    first.write_bytes(b"ilk")
    second = unique_path(tmp_path, name)
    second.write_bytes(b"ikinci")

    assert first != second
    assert first.suffix == second.suffix == ".pdf"
    assert max(len(str(path)) for path in (first, second)) <= WINDOWS_MAX_PATH
    assert first.read_bytes() == b"ilk"
