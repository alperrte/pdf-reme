"""Taşınabilir klasörü yeni sürümle değiştiren yardımcı süreç (Qt yüklenmez)."""

import os
import time
from contextlib import suppress
from pathlib import Path

from pdf_reme.infrastructure.updates.system import (
    INSTALLING_MUTEX,
    WAITING_MUTEX,
    close_handle,
    create_mutex,
    launch,
    mutex_exists,
)
from pdf_reme.infrastructure.updates.workspace import (
    EXE_NAME,
    FAILED_ARGUMENT,
    NEW_FOLDER,
    OLD_FOLDER,
    PACKAGE_NAMES,
    RUN_FOLDER,
    WORK_FOLDER,
)

_APP_EXIT_SECONDS = 30.0
_RENAME_SECONDS = 10.0
_RETRY_SECONDS = 0.25


def _wait_for_app_exit() -> bool:
    deadline = time.monotonic() + _APP_EXIT_SECONDS

    while mutex_exists(WAITING_MUTEX):
        if time.monotonic() > deadline:
            return False

        time.sleep(_RETRY_SECONDS)

    return True


def _rename(source: Path, target: Path) -> None:
    """Dosyayı tutan süreç kapanana kadar dener; var olan hedef ezilmez."""
    deadline = time.monotonic() + _RENAME_SECONDS

    while True:
        try:
            os.rename(source, target)
            return

        except PermissionError:
            if time.monotonic() > deadline:
                raise

            time.sleep(_RETRY_SECONDS)


def _moves(root: Path, work: Path) -> list[tuple[Path, Path]]:
    new, old = work / NEW_FOLDER, work / OLD_FOLDER
    # exe ilk çıkar, en son girer: yarım kalan klasörde program açılamaz.
    moves = [(root / EXE_NAME, old / EXE_NAME)]

    for name in PACKAGE_NAMES:
        if name == EXE_NAME or not (new / name).exists():
            continue

        if (root / name).exists():
            moves.append((root / name, old / name))

        moves.append((new / name, root / name))

    moves.append((new / EXE_NAME, root / EXE_NAME))

    return moves


def _swap(root: Path, work: Path) -> bool:
    """Ya hepsi taşınır ya da yapılanlar geri alınır."""
    done: list[tuple[Path, Path]] = []

    try:
        (work / OLD_FOLDER).mkdir(exist_ok=True)

        for source, target in _moves(root, work):
            _rename(source, target)
            done.append((source, target))

    except OSError:
        for source, target in reversed(done):
            with suppress(OSError):
                _rename(target, source)

        return False

    return True


def apply_update(executable: Path) -> int:
    """`executable`: çalışma klasöründeki `run` kopyasının exe'si."""
    run = executable.resolve().parent
    work, root = run.parent, run.parent.parent

    if not (
        run.name == RUN_FOLDER
        and work.name == WORK_FOLDER
        and (root / EXE_NAME).is_file()
        and (work / NEW_FOLDER / EXE_NAME).is_file()
    ):
        return 1

    # Uygulama bunu görünce kapanır.
    installing = create_mutex(INSTALLING_MUTEX)

    try:
        if not _wait_for_app_exit():
            return 1

        swapped = _swap(root, work)

    finally:
        close_handle(installing)

    with suppress(OSError):
        arguments = [] if swapped else [FAILED_ARGUMENT]
        launch([str(root / EXE_NAME), *arguments], root)

    return 0 if swapped else 1
