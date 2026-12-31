"""Güncellemenin Windows işlemleri: mutex, süreç başlatma ve sorgulama."""

import ctypes
import os
import stat
import subprocess
from pathlib import Path

from pdf_reme.shared.app_identity import IDENTITY

# İki ad da kurulum programına (packaging/windows/PDF-REME.iss) aynen geçer.
# Güncelleyici (kurulum ya da yardımcı), dosyalara dokunurken bunu oluşturur.
INSTALLING_MUTEX = IDENTITY.installing_mutex
# Uygulama bunu kapanana kadar tutar; güncelleyici dosyalara ondan sonra dokunur.
WAITING_MUTEX = IDENTITY.waiting_mutex

_SYNCHRONIZE = 0x00100000
_QUERY_LIMITED_INFORMATION = 0x1000
_ERROR_ACCESS_DENIED = 5
_MAX_PROCESSES = 4096
_MAX_IMAGE_PATH = 32768


def _kernel32() -> ctypes.WinDLL:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenMutexW.argtypes = (
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_wchar_p,
    )
    kernel32.OpenMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = (
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_wchar_p,
    )
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = (
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint32,
    )
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.QueryFullProcessImageNameW.argtypes = (
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_uint32),
    )
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)

    return kernel32


def create_mutex(name: str) -> int | None:
    return _kernel32().CreateMutexW(None, False, name)


def close_handle(handle: int) -> None:
    _kernel32().CloseHandle(handle)


def mutex_exists(name: str) -> bool:
    handle = _kernel32().OpenMutexW(_SYNCHRONIZE, False, name)

    if handle:
        close_handle(handle)
        return True

    # Yönetici olarak çalışan kurulumun nesnesine erişim kapalı olabilir.
    return ctypes.get_last_error() == _ERROR_ACCESS_DENIED


def launch(command: list[str], cwd: Path) -> subprocess.Popen:
    # Açılan program (ve onun açtığı yeni sürüm) bu sürümün PyInstaller
    # değişkenlerini devralmasın.
    return subprocess.Popen(
        command,
        cwd=cwd,
        env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
    )


def _image_path(kernel32: ctypes.WinDLL, pid: int) -> str | None:
    handle = kernel32.OpenProcess(_QUERY_LIMITED_INFORMATION, False, pid)

    if not handle:
        return None

    try:
        buffer = ctypes.create_unicode_buffer(_MAX_IMAGE_PATH)
        size = ctypes.c_uint32(_MAX_IMAGE_PATH)

        if not kernel32.QueryFullProcessImageNameW(
            handle, 0, buffer, ctypes.byref(size)
        ):
            return None

        return buffer.value

    finally:
        kernel32.CloseHandle(handle)


def other_instances_running(executable: Path) -> bool:
    """Aynı programı çalıştıran başka süreç var mı; okunamayan süreç sayılmaz."""
    kernel32 = _kernel32()
    pids = (ctypes.c_uint32 * _MAX_PROCESSES)()
    used = ctypes.c_uint32()

    if not kernel32.K32EnumProcesses(
        pids, ctypes.sizeof(pids), ctypes.byref(used)
    ):
        return False

    wanted = os.path.normcase(executable)
    own = os.getpid()

    for pid in pids[: used.value // ctypes.sizeof(ctypes.c_uint32)]:
        if pid == own:
            continue

        path = _image_path(kernel32, pid)

        if path is not None and os.path.normcase(path) == wanted:
            return True

    return False


def is_link(path: Path) -> bool:
    """Sembolik bağ ya da junction."""
    info = os.lstat(path)

    return (
        stat.S_ISLNK(info.st_mode)
        or info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    )
