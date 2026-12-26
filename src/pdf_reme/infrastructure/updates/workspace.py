"""Taşınabilir güncellemenin klasör düzeni, yazılabilirlik ve temizlik."""

import os
import shutil
import stat
import time
from contextlib import suppress
from itertools import count
from pathlib import Path

from pdf_reme.infrastructure.updates.system import (
    INSTALLING_MUTEX,
    is_link,
    mutex_exists,
)

EXE_NAME = "PDF-REME.exe"
INTERNAL_FOLDER = "_internal"
PACKAGE_FOLDERS = (INTERNAL_FOLDER, "runtime")
# Paketin kök dizinindeki her şey; kullanıcının başka dosyasına dokunulmaz.
PACKAGE_NAMES = (
    EXE_NAME,
    "LICENSE",
    "THIRD-PARTY-NOTICES.md",
    *PACKAGE_FOLDERS,
)
# build_portable.ps1 ile aynı: paketteki her dosyanın listesi.
PACKAGE_LIST = f"{INTERNAL_FOLDER}/package-files.txt"

WORK_FOLDER = ".pdf-reme-update"
NEW_FOLDER = "new"
RUN_FOLDER = "run"
OLD_FOLDER = "old"

APPLY_ARGUMENT = "--apply-update"
FAILED_ARGUMENT = "--update-failed"

_CLEANUP_ATTEMPTS = 5
_CLEANUP_DELAY_SECONDS = 2.0


def helper_executable(root: Path) -> Path:
    return root / WORK_FOLDER / RUN_FOLDER / EXE_NAME


def free_path(path: Path) -> Path:
    """`path` doluysa adına " (1)", " (2)"… eklenmiş boş yol."""
    candidate = path

    for number in count(1):
        if not os.path.lexists(candidate):
            break

        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")

    return candidate


def _delete_read_only(function, path, _error) -> None:
    with suppress(OSError):
        os.chmod(path, stat.S_IWRITE)
        function(path)


def remove_work_folder(root: Path) -> bool:
    """Çalışma klasörünü siler; silinemiyor ya da silinmemeliyse False."""
    work = root / WORK_FOLDER

    if not os.path.lexists(work):
        return True

    # Bağ izlenmez; yardımcı çalışırken dosyalarına dokunulmaz.
    if is_link(work) or not work.is_dir() or mutex_exists(INSTALLING_MUTEX):
        return False

    # Geri alınamamış bir değişimin tek kopyası silinmez.
    if any(
        (work / OLD_FOLDER / name).exists() and not (root / name).exists()
        for name in PACKAGE_NAMES
    ):
        return False

    shutil.rmtree(work, onerror=_delete_read_only)

    return not os.path.lexists(work)


def is_writable(root: Path) -> bool:
    """Uygulama klasöründe çalışma klasörü açılıp silinebiliyor mu."""
    try:
        if not remove_work_folder(root):
            return False

        (root / WORK_FOLDER).mkdir()
        (root / WORK_FOLDER).rmdir()

    except OSError:
        return False

    return True


def clean_leftovers(
    root: Path,
    *,
    attempts: int = _CLEANUP_ATTEMPTS,
    delay: float = _CLEANUP_DELAY_SECONDS,
) -> None:
    """Açılıştaki temizlik; yardımcı henüz kapanıyor olabilir."""
    for _attempt in range(attempts):
        with suppress(OSError):
            if remove_work_folder(root):
                return

        time.sleep(delay)
