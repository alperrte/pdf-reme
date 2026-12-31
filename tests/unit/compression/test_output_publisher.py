import errno
import logging
import os
import random
import shutil
import stat
import subprocess
import sys
import threading
import time
from hashlib import sha256
from pathlib import Path

import pikepdf
import pytest

from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.application.compression.plan import PdfCompressionPlan
from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher
from pdf_reme.infrastructure.pdf.pdf_structure_compression_engine import (
    PdfStructureCompressionEngine,
)

windows_only = pytest.mark.skipif(
    sys.platform != "win32",
    reason="Windows dosya kilidi davranışı",
)
posix_only = pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX dosya izinleri ve hard link davranışı",
)

CONTENT = random.Random(17).randbytes(300_000)
LOCK_SECONDS = 0.5
TWO_HOURS = 2 * 60 * 60
OWN_TEMP_NAME = ".pdf-reme-0123456789abcdef.pdf"


@pytest.fixture(autouse=True)
def isolated_undeleted_temps(monkeypatch):
    monkeypatch.setattr(OutputPublisher, "_undeleted_temps", set())


@pytest.fixture
def candidate(tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    path = staging / "candidate.pdf"
    path.write_bytes(CONTENT)

    return path


@pytest.fixture
def target(tmp_path):
    directory = tmp_path / "target"
    directory.mkdir()

    return directory


def _names(directory):
    return sorted(path.name for path in directory.iterdir())


def _assert_fails(publisher, candidate, output, reason):
    with pytest.raises(CompressionError) as error:
        publisher.publish(candidate, output)

    assert error.value.reason == reason
    assert str(output.parent) not in str(error.value)


def _symlink(link, destination, **options):
    try:
        link.symlink_to(destination, **options)
    except OSError:
        pytest.skip("sembolik bağ oluşturma izni yok")


def test_publish_copies_candidate_exactly(candidate, target):
    output = target / "output.pdf"

    OutputPublisher().publish(candidate, output)

    assert output.read_bytes() == CONTENT
    assert candidate.read_bytes() == CONTENT
    assert _names(target) == ["output.pdf"]


def test_missing_output_directory_is_created(candidate, tmp_path):
    output = tmp_path / "yeni" / "klasör" / "output.pdf"

    OutputPublisher().publish(candidate, output)

    assert output.read_bytes() == CONTENT


def test_engine_candidate_is_published(candidate, target, tmp_path):
    source = tmp_path / "source.pdf"

    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.save(source)

    candidate.unlink()
    output = target / "output.pdf"

    result = PdfStructureCompressionEngine().apply(
        source,
        candidate,
        PdfCompressionPlan(images=()),
    )
    OutputPublisher().publish(result.output_path, output)

    assert output.stat().st_size == result.output_size_bytes

    with pikepdf.open(output) as pdf:
        assert len(pdf.pages) == 1


def test_existing_output_is_not_overwritten(candidate, target):
    output = target / "output.pdf"
    output.write_bytes(b"mevcut")

    with pytest.raises(FileExistsError, match="zaten var"):
        OutputPublisher().publish(candidate, output)

    assert output.read_bytes() == b"mevcut"
    assert candidate.read_bytes() == CONTENT
    assert _names(target) == ["output.pdf"]


def test_output_created_during_publish_is_not_overwritten(
    candidate,
    target,
    monkeypatch,
):
    output = target / "output.pdf"
    fsync = os.fsync

    def fsync_then_create_output(descriptor):
        fsync(descriptor)
        output.write_bytes(b"araya giren")

    monkeypatch.setattr(os, "fsync", fsync_then_create_output)

    with pytest.raises(FileExistsError, match="zaten var"):
        OutputPublisher().publish(candidate, output)

    assert output.read_bytes() == b"araya giren"
    assert candidate.read_bytes() == CONTENT
    assert _names(target) == ["output.pdf"]


def _fill_disk(error_number):
    def copy(source, destination):
        destination.write(source.read(1000))
        raise OSError(error_number, "yapay hata")

    return copy


def _copy_half(source, destination):
    destination.write(source.read(len(CONTENT) // 2))


def _fail_with_io_error(*args):
    raise OSError(errno.EIO, "yapay hata")


MOVE_FUNCTION = "rename" if sys.platform == "win32" else "link"


@pytest.mark.parametrize(
    ("owner", "name", "replacement", "reason"),
    [
        (
            shutil,
            "copyfileobj",
            _fill_disk(errno.ENOSPC),
            CompressionErrorReason.DISK_FULL,
        ),
        (
            shutil,
            "copyfileobj",
            _fill_disk(errno.EDQUOT),
            CompressionErrorReason.DISK_FULL,
        ),
        (
            shutil,
            "copyfileobj",
            _copy_half,
            CompressionErrorReason.OUTPUT_WRITE_FAILED,
        ),
        (
            os,
            "fsync",
            _fail_with_io_error,
            CompressionErrorReason.OUTPUT_WRITE_FAILED,
        ),
        (
            os,
            MOVE_FUNCTION,
            _fail_with_io_error,
            CompressionErrorReason.OUTPUT_WRITE_FAILED,
        ),
    ],
    ids=["disk_full", "quota", "half_copy", "fsync", "move"],
)
def test_failure_leaves_no_output_or_temporary_file(
    candidate,
    target,
    monkeypatch,
    owner,
    name,
    replacement,
    reason,
):
    monkeypatch.setattr(owner, name, replacement)

    _assert_fails(
        OutputPublisher(),
        candidate,
        target / "output.pdf",
        reason,
    )

    assert _names(target) == []
    assert candidate.read_bytes() == CONTENT


def test_missing_candidate_is_reported(candidate, target):
    candidate.unlink()

    _assert_fails(
        OutputPublisher(),
        candidate,
        target / "output.pdf",
        CompressionErrorReason.OUTPUT_WRITE_FAILED,
    )

    assert _names(target) == []


def test_parent_that_is_a_file_is_not_reported_as_existing_output(
    candidate,
    target,
):
    parent = target / "dosya"
    parent.write_bytes(b"x")

    with pytest.raises(CompressionError) as error:
        OutputPublisher().publish(candidate, parent / "output.pdf")

    assert error.value.reason == CompressionErrorReason.OUTPUT_WRITE_FAILED


def test_cleanup_failure_does_not_hide_original_error(
    candidate,
    target,
    monkeypatch,
    caplog,
):
    publisher = OutputPublisher()

    def fail_move(*args):
        raise RuntimeError("asıl hata")

    def fail_unlink(*args, **kwargs):
        raise PermissionError("kilitli")

    monkeypatch.setattr(publisher, "_move", fail_move)
    monkeypatch.setattr(Path, "unlink", fail_unlink)

    with pytest.raises(RuntimeError, match="asıl hata"):
        publisher.publish(candidate, target / "output.pdf")

    assert "Geçici dosya silinemedi" in caplog.text


def _old_file(path, data=b"artik"):
    path.write_bytes(data)
    _age(path)

    return path


def _age(path):
    moment = time.time() - TWO_HOURS
    os.utime(path, (moment, moment))


def test_only_own_stale_temporary_files_are_removed(candidate, target):
    _old_file(target / OWN_TEMP_NAME)
    kept = [
        ".pdf-reme-notlar.pdf",
        ".pdf-reme-0123456789abcde.pdf",
        ".pdf-reme-0123456789abcdef0.pdf",
        ".pdf-reme-1123456789abcdeg.pdf",
        ".pdf-reme-2123456789abcdef.pdf.bak",
        "pdf-reme-3123456789abcdef.pdf",
        "rapor.pdf",
    ]

    for name in kept:
        _old_file(target / name)

    recent = target / ".pdf-reme-fedcba9876543210.pdf"
    recent.write_bytes(b"yeni")
    folder = target / ".pdf-reme-00000000000000ff.pdf"
    folder.mkdir()
    _age(folder)

    OutputPublisher().publish(candidate, target / "output.pdf")

    assert _names(target) == sorted(
        kept + [recent.name, folder.name, "output.pdf"]
    )


def test_stale_age_follows_the_injected_clock(candidate, target):
    (target / OWN_TEMP_NAME).write_bytes(b"artik")
    publisher = OutputPublisher(clock=lambda: time.time() + TWO_HOURS)

    publisher.publish(candidate, target / "output.pdf")

    assert _names(target) == ["output.pdf"]


def test_stale_symlink_is_not_followed_or_removed(
    candidate,
    target,
    tmp_path,
):
    victim = _old_file(tmp_path / "victim.pdf")
    link = target / OWN_TEMP_NAME
    _symlink(link, victim)
    publisher = OutputPublisher(clock=lambda: time.time() + TWO_HOURS)

    publisher.publish(candidate, target / "output.pdf")

    assert link.is_symlink()
    assert victim.read_bytes() == b"artik"


def test_cleanup_scan_failure_does_not_block_publish(
    candidate,
    target,
    monkeypatch,
    caplog,
):
    monkeypatch.setattr(os, "scandir", _fail_with_io_error)
    output = target / "output.pdf"

    with caplog.at_level(logging.WARNING):
        OutputPublisher().publish(candidate, output)

    assert output.read_bytes() == CONTENT
    assert "aranamadı" in caplog.text


def test_long_output_path(candidate, tmp_path):
    output = tmp_path / ("u" * 100) / ("z" * 100) / ("n" * 60 + ".pdf")
    assert len(str(output)) > 260

    OutputPublisher().publish(candidate, output)

    assert output.read_bytes() == CONTENT


def test_path_with_turkish_and_special_characters(candidate, tmp_path):
    output = (
        tmp_path
        / "Çıktı klasörü (ğüşİöç) #1 & %50"
        / "sıkıştırılmış dosya – son [v2]'.pdf"
    )

    OutputPublisher().publish(candidate, output)

    assert output.read_bytes() == CONTENT
    assert _names(output.parent) == [output.name]


def test_symlinked_output_directory(candidate, target, tmp_path):
    link = tmp_path / "link"
    _symlink(link, target, target_is_directory=True)

    OutputPublisher().publish(candidate, link / "output.pdf")

    assert link.is_symlink()
    assert (target / "output.pdf").read_bytes() == CONTENT
    assert _names(target) == ["output.pdf"]


@pytest.mark.parametrize("kind", ["hard_link", "symlink"])
def test_output_linked_to_source_leaves_source_intact(
    candidate,
    target,
    tmp_path,
    kind,
):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"kaynak")
    output = target / "output.pdf"

    if kind == "hard_link":
        os.link(source, output)
    else:
        _symlink(output, source)

    with pytest.raises(FileExistsError):
        OutputPublisher().publish(candidate, output)

    assert source.read_bytes() == b"kaynak"
    assert _names(target) == ["output.pdf"]


def test_dangling_symlink_output_is_not_followed(
    candidate,
    target,
    tmp_path,
):
    missing = tmp_path / "missing.pdf"
    output = target / "output.pdf"
    _symlink(output, missing)

    with pytest.raises(FileExistsError):
        OutputPublisher().publish(candidate, output)

    assert output.is_symlink()
    assert not missing.exists()


def _lock(path):
    """Dosyayı paylaşımsız açar; kilidi kaldıran fonksiyonu döndürür."""
    import ctypes
    from ctypes import wintypes

    generic_read = 0x80000000
    open_existing = 3
    normal_attributes = 0x80

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    handle = kernel32.CreateFileW(
        str(path),
        generic_read,
        0,
        None,
        open_existing,
        normal_attributes,
        None,
    )

    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())

    return lambda: kernel32.CloseHandle(handle)


def _lock_temp_before_rename(monkeypatch, release_after=None):
    """İlk rename'den hemen önce geçici dosyayı gerçekten kilitler."""
    rename = os.rename
    locks = []

    def lock_then_rename(source, destination):
        if not locks:
            release = _lock(source)

            if release_after is not None:
                timer = threading.Timer(release_after, release)
                timer.start()
                release = timer.join

            locks.append(release)

        rename(source, destination)

    monkeypatch.setattr(os, "rename", lock_then_rename)

    return locks


@windows_only
def test_short_lock_on_temporary_file_is_retried(
    candidate,
    target,
    monkeypatch,
):
    locks = _lock_temp_before_rename(monkeypatch, LOCK_SECONDS)
    output = target / "output.pdf"

    OutputPublisher().publish(candidate, output)
    locks[0]()

    assert output.read_bytes() == CONTENT
    assert _names(target) == ["output.pdf"]


@windows_only
def test_short_lock_on_candidate_is_retried(candidate, target):
    release = _lock(candidate)
    timer = threading.Timer(LOCK_SECONDS, release)
    timer.start()
    output = target / "output.pdf"

    try:
        OutputPublisher().publish(candidate, output)
    finally:
        timer.join()

    assert output.read_bytes() == CONTENT
    assert _names(target) == ["output.pdf"]


@windows_only
def test_permanently_locked_candidate_is_reported(candidate, target):
    delays = []
    release = _lock(candidate)

    try:
        _assert_fails(
            OutputPublisher(sleep=delays.append),
            candidate,
            target / "output.pdf",
            CompressionErrorReason.OUTPUT_LOCKED,
        )
    finally:
        release()

    assert sum(delays) == pytest.approx(2.55)
    assert _names(target) == []


@windows_only
def test_permanent_lock_leaves_no_output_and_temp_is_removed_later(
    candidate,
    target,
    tmp_path,
    monkeypatch,
    caplog,
):
    locks = _lock_temp_before_rename(monkeypatch)
    delays = []
    publisher = OutputPublisher(sleep=delays.append)
    output = target / "output.pdf"

    try:
        _assert_fails(
            publisher,
            candidate,
            output,
            CompressionErrorReason.OUTPUT_LOCKED,
        )

        assert not output.exists()
        assert len(_names(target)) == 1
        assert "Geçici dosya silinemedi" in caplog.text
        # Hem taşıma hem de geçici dosyayı silme yeniden denenir.
        assert sum(delays) == pytest.approx(2 * 2.55)
    finally:
        locks[0]()

    # Yeni bir örnek, başka klasör: yaşına bakılmadan silinir.
    OutputPublisher().publish(candidate, tmp_path / "other.pdf")

    assert _names(target) == []


@windows_only
def test_locked_existing_output_is_not_retried(candidate, target):
    output = target / "output.pdf"
    output.write_bytes(b"mevcut")
    delays = []
    release = _lock(output)

    try:
        with pytest.raises(FileExistsError):
            OutputPublisher(sleep=delays.append).publish(candidate, output)
    finally:
        release()

    assert delays == []
    assert output.read_bytes() == b"mevcut"


@windows_only
@pytest.mark.parametrize("winerror", [39, 112])
def test_windows_disk_full_codes_are_reported(
    candidate,
    target,
    monkeypatch,
    winerror,
):
    def fail_rename(*args):
        raise OSError(0, "yapay hata", None, winerror)

    monkeypatch.setattr(os, "rename", fail_rename)

    _assert_fails(
        OutputPublisher(),
        candidate,
        target / "output.pdf",
        CompressionErrorReason.DISK_FULL,
    )

    assert _names(target) == []


@posix_only
@pytest.mark.parametrize(
    ("mask", "mode"),
    [(0o022, 0o644), (0o077, 0o600), (0o002, 0o664)],
    ids=["umask_022", "umask_077", "umask_002"],
)
def test_output_mode_follows_umask(candidate, target, mask, mode):
    output = target / "output.pdf"
    previous = os.umask(mask)

    try:
        OutputPublisher().publish(candidate, output)
    finally:
        os.umask(previous)

    assert stat.S_IMODE(output.stat().st_mode) == mode
    assert output.stat().st_nlink == 1


@posix_only
@pytest.mark.parametrize(
    "error_number",
    [
        errno.EPERM,
        errno.EOPNOTSUPP,
        errno.ENOTSUP,
        errno.EXDEV,
        errno.ENOSYS,
        errno.EMLINK,
    ],
    ids=errno.errorcode.get,
)
def test_unsupported_hard_link_is_reported(
    candidate,
    target,
    monkeypatch,
    error_number,
):
    def fail_link(*args):
        raise OSError(error_number, "yapay hata")

    monkeypatch.setattr(os, "link", fail_link)

    _assert_fails(
        OutputPublisher(),
        candidate,
        target / "output.pdf",
        CompressionErrorReason.HARD_LINK_UNSUPPORTED,
    )

    assert _names(target) == []


@pytest.fixture
def exfat_volume(tmp_path):
    image = tmp_path / "exfat.dmg"
    volume = tmp_path / "volume"
    volume.mkdir()
    subprocess.run(
        ["hdiutil", "create", "-size", "20m", "-fs", "ExFAT", image],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["hdiutil", "attach", image, "-nobrowse", "-mountpoint", volume],
        check=True,
        capture_output=True,
    )

    try:
        yield volume
    finally:
        subprocess.run(
            ["hdiutil", "detach", volume, "-force"],
            check=True,
            capture_output=True,
        )


@pytest.mark.skipif(
    sys.platform != "darwin",
    reason="exFAT disk imajı macOS aracıyla oluşturulur",
)
def test_real_volume_without_hard_links(candidate, exfat_volume):
    existing = exfat_volume / "existing.pdf"
    existing.write_bytes(b"mevcut")
    before = _names(exfat_volume)

    with pytest.raises(FileExistsError):
        OutputPublisher().publish(candidate, existing)

    _assert_fails(
        OutputPublisher(),
        candidate,
        exfat_volume / "output.pdf",
        CompressionErrorReason.HARD_LINK_UNSUPPORTED,
    )

    assert existing.read_bytes() == b"mevcut"
    assert not [
        name
        for name in set(_names(exfat_volume)) - set(before)
        # macOS birimde kendi sistem klasörlerini açabilir.
        if name.endswith(".pdf")
    ]


@posix_only
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root dosya izinlerini aşar",
)
def test_read_only_directory_is_reported(candidate, target):
    target.chmod(0o500)

    try:
        _assert_fails(
            OutputPublisher(),
            candidate,
            target / "output.pdf",
            CompressionErrorReason.PERMISSION_DENIED,
        )
        assert _names(target) == []
    finally:
        target.chmod(0o700)


@posix_only
def test_temp_left_after_link_is_removed_by_next_publish(
    candidate,
    target,
    monkeypatch,
    caplog,
):
    def fail_unlink(*args, **kwargs):
        raise PermissionError(errno.EACCES, "yapay hata")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail_unlink)
        OutputPublisher().publish(candidate, target / "first.pdf")

    assert len(_names(target)) == 2
    assert "Geçici dosya silinemedi" in caplog.text

    OutputPublisher().publish(candidate, target / "second.pdf")

    assert _names(target) == ["first.pdf", "second.pdf"]
    assert (target / "first.pdf").read_bytes() == CONTENT


def test_only_the_expected_content_is_published(candidate, target):
    output = target / "output.pdf"
    expected = sha256(CONTENT).digest()
    candidate.write_bytes(CONTENT[::-1])

    with pytest.raises(CompressionError) as failure:
        OutputPublisher().publish(candidate, output, sha256=expected)

    assert failure.value.reason is CompressionErrorReason.OUTPUT_WRITE_FAILED
    assert _names(target) == []

    candidate.write_bytes(CONTENT)
    OutputPublisher().publish(candidate, output, sha256=expected)

    assert output.read_bytes() == CONTENT
