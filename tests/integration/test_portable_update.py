"""Taşınabilir güncelleme: paket doğrulama, hazırlık, değişim ve temizlik.

Her şey geçici klasördeki sahte bir kurulumla yapılır; program başlatılmaz.
"""

import _winapi
import os
import stat
import subprocess
import sys
import zipfile
from collections import namedtuple
from pathlib import Path

import pytest

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.infrastructure.updates import package, swap, system, workspace

ROOT = Path(__file__).resolve().parents[2]
TOP = "PDF-REME-v9.9.9-Portable"
EXE = "PDF-REME.exe"
LIST = "_internal/package-files.txt"
SOFFICE = "runtime/libreoffice/program/soffice.exe"


@pytest.fixture(autouse=True)
def own_mutex_names(monkeypatch):
    for module in (swap, workspace):
        for name in ("INSTALLING_MUTEX", "WAITING_MUTEX"):
            if hasattr(module, name):
                value = f"{getattr(system, name)}-test-{os.getpid()}"
                monkeypatch.setattr(module, name, value)

    monkeypatch.setattr(swap, "_RENAME_SECONDS", 0.5)


def _files(version, *extra):
    names = [EXE, "LICENSE", "THIRD-PARTY-NOTICES.md", "_internal/base.dll"]
    names += [SOFFICE, *extra]
    files = {name: f"{version} {name}".encode() for name in names}
    files[LIST] = "\r\n".join([*names, LIST]).encode()

    return files


def _write(root, files):
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def _tree(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "Uygulama klasörü"
    _write(folder, _files("eski", "_internal/old-only.dll"))

    return folder


def _zip(path, files, extra=(), change=None):
    """`extra`: olduğu gibi yazılan ham adlar; `change`: (ad, girdi düzeltme)."""
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            info = zipfile.ZipInfo(f"{TOP}/{name}")
            archive.writestr(info, content)

            if change is not None and name == change[0]:
                change[1](info)

        for name in extra:
            info = zipfile.ZipInfo("x")
            # Kurucu ters bölüyü düzeltir; düşmanca ad sonradan verilir.
            info.filename = name
            archive.writestr(info, b"x")

    return path


@pytest.fixture
def archive(tmp_path):
    return _zip(tmp_path / f"{TOP}.zip", _files("yeni", "_internal/new.dll"))


def _prepare(archive, root, token=None, report=lambda percent: None):
    package.prepare_update(
        archive, root, TOP, report, token or CancellationToken()
    )


def _work(root):
    return root / workspace.WORK_FOLDER


def _assert_refused(archive, root):
    before = _tree(root)

    with pytest.raises(package.PackageRefused):
        _prepare(archive, root)

    assert _tree(root) == before
    assert not _work(root).exists()


def test_prepare_builds_the_new_version_and_the_helper(archive, root):
    before = _tree(root)
    reported = []

    _prepare(archive, root, report=reported.append)

    new = _files("yeni", "_internal/new.dll")
    assert _tree(_work(root) / "new") == new
    assert _tree(_work(root) / "run") == {
        name: content
        for name, content in before.items()
        if name == EXE or name.startswith("_internal/")
    }
    assert reported[-1] == 100
    # Kurulu dosyalara henüz dokunulmadı.
    assert {
        name: content
        for name, content in _tree(root).items()
        if not name.startswith(workspace.WORK_FOLDER)
    } == before


def test_user_files_inside_package_folders_are_kept(archive, root):
    user = {
        "_internal/notlarım.txt": b"not",
        "_internal/alt/ayar.ini": b"ayar",
        "_internal/new.dll": "kullanıcının".encode(),
        "runtime/libreoffice/benim.xcu": b"xcu",
        "_internal/__pycache__/a.pyc": b"pyc",
        "kendi belgem.pdf": b"kokteki",
    }
    _write(root, user)

    _prepare(archive, root)

    new = _tree(_work(root) / "new")
    assert new["_internal/notlarım.txt"] == b"not"
    assert new["_internal/alt/ayar.ini"] == b"ayar"
    assert new["runtime/libreoffice/benim.xcu"] == b"xcu"
    assert new["_internal/new.dll"] == b"yeni _internal/new.dll"
    assert new["_internal/new (1).dll"] == "kullanıcının".encode()
    # Eski paketin dosyası, önbellek ve kökteki belge taşınmaz.
    assert "_internal/old-only.dll" not in new
    assert not [name for name in new if "pycache" in name or ".pdf" in name]


@pytest.mark.parametrize(
    "name",
    [
        f"{TOP}/../evil.txt",
        f"{TOP}/_internal/../../evil",
        f"{TOP}/_internal//x",
        f"{TOP}/_internal/./x",
        f"/{TOP}/LICENSE",
        f"C:/{TOP}/LICENSE",
        f"{TOP}/_internal/C:x",
        f"{TOP}\\_internal\\x",
        f"{TOP}/_internal/..\\..\\x",
        f"{TOP}/_internal/a\x01b",
        f"{TOP}/_internal/a?b",
        f"{TOP}/_internal/trailing.",
        f"{TOP}/_internal/trailing ",
        f"{TOP}/_internal/CON",
        f"{TOP}/_internal/nul.txt",
        f"{TOP}/_internal/Com1.dll",
        f"{TOP}/kullanici.pdf",
        f"{TOP}/data/a",
        f"{TOP}/LICENSE/child",
        f"{TOP}/runtime",
        f"{TOP}/_internal/base.dll/child",
        f"{TOP}/_internal/BASE.dll",
        f"{TOP}/license",
        "Other-Folder/_internal/x",
        TOP,
    ],
)
def test_hostile_name_refuses_the_whole_package(tmp_path, root, name):
    archive = _zip(tmp_path / "a.zip", _files("yeni"), extra=[name])

    _assert_refused(archive, root)


def _symlink(info):
    info.external_attr = (stat.S_IFLNK | 0o777) << 16


def _encrypted(info):
    info.flag_bits |= 0x1


def _claims_less(info):
    info.file_size -= 1


def _claims_more(info):
    info.file_size += 1


@pytest.mark.parametrize(
    "change", [_symlink, _encrypted, _claims_less, _claims_more]
)
def test_dishonest_entry_is_refused(tmp_path, root, change):
    archive = _zip(
        tmp_path / "a.zip",
        _files("yeni"),
        change=("_internal/base.dll", change),
    )

    _assert_refused(archive, root)


@pytest.mark.parametrize("missing", [EXE, LIST])
def test_required_member_is_missing(tmp_path, root, missing):
    files = _files("yeni")
    del files[missing]

    _assert_refused(_zip(tmp_path / "a.zip", files), root)


def test_truncated_archive_is_refused(archive, root):
    archive.write_bytes(archive.read_bytes()[:-40])

    _assert_refused(archive, root)


@pytest.mark.parametrize("limit", ["_MAX_ENTRIES", "_MAX_UNPACKED_BYTES"])
def test_oversized_package_is_refused(monkeypatch, archive, root, limit):
    monkeypatch.setattr(package, limit, 3)

    _assert_refused(archive, root)


def test_installation_without_a_file_list_is_refused(archive, root):
    (root / LIST).unlink()

    _assert_refused(archive, root)


@pytest.mark.parametrize("line", ["../x", "C:/x", "_internal\\x"])
def test_hostile_file_list_is_refused(archive, root, line):
    (root / LIST).write_text(line, encoding="utf-8")

    _assert_refused(archive, root)


def test_link_inside_a_package_folder_is_refused(tmp_path, archive, root):
    target = tmp_path / "outside"
    _write(target, {"belge.pdf": b"disarida"})
    _winapi.CreateJunction(str(target), str(root / "_internal" / "bag"))

    with pytest.raises(package.PackageRefused):
        _prepare(archive, root)

    assert _tree(target) == {"belge.pdf": b"disarida"}
    assert not _work(root).exists()


def test_no_space(monkeypatch, archive, root):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(
        package.shutil, "disk_usage", lambda path: usage(100, 90, 10)
    )

    with pytest.raises(package.NotEnoughSpace):
        _prepare(archive, root)

    assert not _work(root).exists()


@pytest.mark.parametrize("cancel_at", [1, 100])
def test_cancel_removes_the_work_folder(archive, root, cancel_at):
    before = _tree(root)
    token = CancellationToken()

    def report(percent):
        if percent >= cancel_at:
            token.cancel()

    with pytest.raises(CompressionCancelled):
        _prepare(archive, root, token, report)

    assert _tree(root) == before
    assert not _work(root).exists()


def test_writable_check(tmp_path, root):
    assert workspace.is_writable(root)
    assert not _work(root).exists()
    assert not workspace.is_writable(tmp_path / "yok" / "klasör")

    # Aynı adda bir dosya varsa ona dokunulmaz.
    _work(root).write_bytes(b"kullanici")
    assert not workspace.is_writable(root)
    assert _work(root).read_bytes() == b"kullanici"


@pytest.fixture
def prepared(archive, root):
    _write(root, {"kendi belgem.pdf": b"kokteki", "_internal/benim.txt": b"n"})
    _prepare(archive, root)

    return root


@pytest.fixture
def launched(monkeypatch):
    calls = []
    monkeypatch.setattr(
        swap, "launch", lambda command, cwd: calls.append((command, cwd))
    )

    return calls


def _installed(root):
    return {
        name: content
        for name, content in _tree(root).items()
        if not name.startswith(workspace.WORK_FOLDER)
    }


def test_swap_replaces_only_the_package(prepared, launched):
    root = prepared

    assert swap.apply_update(workspace.helper_executable(root)) == 0

    assert _installed(root) == {
        **_files("yeni", "_internal/new.dll"),
        "_internal/benim.txt": b"n",
        "kendi belgem.pdf": b"kokteki",
    }
    assert launched == [([str(root / EXE)], root)]
    assert not system.mutex_exists(swap.INSTALLING_MUTEX)

    workspace.clean_leftovers(root, attempts=1, delay=0)

    assert not _work(root).exists()


@pytest.mark.parametrize(
    "locked", [EXE, "LICENSE", "_internal/base.dll", SOFFICE]
)
def test_swap_rolls_back_when_a_file_is_locked(prepared, launched, locked):
    root = prepared
    before = _installed(root)

    # Windows'ta açık dosya (ve onu içeren klasör) yeniden adlandırılamaz.
    with (root / locked).open("rb"):
        assert swap.apply_update(workspace.helper_executable(root)) == 1

    assert _installed(root) == before
    assert launched == [([str(root / EXE), "--update-failed"], root)]


def test_swap_waits_for_the_application(monkeypatch, prepared, launched):
    before = _installed(prepared)
    monkeypatch.setattr(swap, "_APP_EXIT_SECONDS", 0.5)
    signal = system.create_mutex(swap.WAITING_MUTEX)

    try:
        assert swap.apply_update(workspace.helper_executable(prepared)) == 1
    finally:
        system.close_handle(signal)

    assert _installed(prepared) == before
    assert not launched


@pytest.mark.parametrize(
    "helper",
    [
        "run/PDF-REME.exe",
        ".pdf-reme-update/other/PDF-REME.exe",
        "other/run/PDF-REME.exe",
    ],
)
def test_helper_refuses_an_unexpected_layout(prepared, launched, helper):
    before = _tree(prepared)

    assert swap.apply_update(prepared / helper) == 1
    assert _tree(prepared) == before
    assert not launched


def test_cleanup_keeps_the_only_copy_of_a_file(prepared):
    old = _work(prepared) / "old"
    old.mkdir()
    (prepared / "LICENSE").rename(old / "LICENSE")

    assert not workspace.remove_work_folder(prepared)
    assert (old / "LICENSE").is_file()


def test_cleanup_waits_while_the_helper_works(prepared):
    signal = system.create_mutex(workspace.INSTALLING_MUTEX)

    try:
        assert not workspace.remove_work_folder(prepared)
    finally:
        system.close_handle(signal)

    (_work(prepared) / "new" / EXE).chmod(stat.S_IREAD)

    assert workspace.remove_work_folder(prepared)
    assert not _work(prepared).exists()


def test_cleanup_does_not_follow_a_link(tmp_path, root):
    target = tmp_path / "outside"
    _write(target, {"belge.pdf": b"disarida"})
    _winapi.CreateJunction(str(target), str(_work(root)))

    assert not workspace.remove_work_folder(root)
    assert _tree(target) == {"belge.pdf": b"disarida"}


def test_other_instances_of_the_same_program(tmp_path):
    executable = Path(sys.executable)
    # Sanal ortamın python.exe'si asıl yorumlayıcıyı ayrı süreç olarak açar.
    base = Path(getattr(sys, "_base_executable", sys.executable))
    child = subprocess.Popen(
        [str(base), "-c", "import sys; print(flush=True); sys.stdin.read()"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )

    try:
        child.stdout.readline()
        assert system.other_instances_running(base)
        assert not system.other_instances_running(
            tmp_path / executable.name
        )

    finally:
        child.communicate()


def test_helper_does_not_load_qt():
    script = (
        "import sys, pdf_reme.infrastructure.updates.swap;"
        "print([name for name in sys.modules if name.startswith('PySide')])"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "[]"


def test_build_script_writes_the_same_file_list():
    script = (ROOT / "packaging" / "windows" / "build_portable.ps1").read_text(
        encoding="utf-8-sig"
    )

    assert workspace.PACKAGE_LIST.replace("/", "\\") in script
