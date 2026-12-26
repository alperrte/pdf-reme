"""Taşınabilir güncelleme paketini doğrular ve çalışma klasörüne hazırlar."""

import errno
import os
import shutil
import stat
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path

from pdf_reme.application.compression.cancellation import CancellationToken
from pdf_reme.infrastructure.updates.system import is_link
from pdf_reme.infrastructure.updates.workspace import (
    EXE_NAME,
    INTERNAL_FOLDER,
    NEW_FOLDER,
    PACKAGE_FOLDERS,
    PACKAGE_LIST,
    PACKAGE_NAMES,
    RUN_FOLDER,
    WORK_FOLDER,
    free_path,
    remove_work_folder,
)

_MAX_ENTRIES = 20_000
_MAX_UNPACKED_BYTES = 4 * 1024**3
_CHUNK_BYTES = 1024 * 1024
_ENCRYPTED_FLAG = 0x1
_FORBIDDEN_CHARACTERS = frozenset('<>:"|?*\\\x7f') | {
    chr(code) for code in range(32)
}
_RESERVED_NAMES = frozenset(
    ("con", "prn", "aux", "nul", "conin$", "conout$")
    + tuple(f"{port}{number}" for port in ("com", "lpt") for number in "123456789")
)
_IGNORED_FOLDER = "__pycache__"

Entries = list[tuple[zipfile.ZipInfo, tuple[str, ...]]]


class PackageRefused(Exception):
    """Paket ya da kurulu klasör otomatik güncellemeye uygun değil."""


class NotEnoughSpace(Exception):
    pass


def _safe_parts(path: str) -> tuple[str, ...]:
    """'/' ile ayrılmış göreli yolun, Windows'ta aynen yazılabilen parçaları."""
    parts = tuple(path.split("/"))

    for part in parts:
        if (
            not part
            or part[-1] in ". "
            or _FORBIDDEN_CHARACTERS.intersection(part)
            or part.split(".")[0].rstrip().casefold() in _RESERVED_NAMES
        ):
            raise PackageRefused(f"Güvensiz yol: {path!r}")

    return parts


def _package_entries(archive: zipfile.ZipFile, top_folder: str) -> Entries:
    """Paketteki dosyalar; tek bir girdi bile kural dışıysa paket reddedilir."""
    infos = archive.infolist()

    if len(infos) > _MAX_ENTRIES:
        raise PackageRefused("Pakette çok fazla girdi var.")

    entries: Entries = []
    files: set[str] = set()
    folders: set[str] = set()

    for info in infos:
        # `filename` ters bölüyü '/' yapar; denetim ham ada bakar.
        name = info.orig_filename
        is_folder = name.endswith("/")
        parts = _safe_parts(name.removesuffix("/"))

        if (
            parts[0] != top_folder
            or stat.S_ISLNK(info.external_attr >> 16)
            or info.flag_bits & _ENCRYPTED_FLAG
        ):
            raise PackageRefused(f"Beklenmeyen girdi: {name!r}")

        relative = parts[1:]

        if not relative:
            if not is_folder:
                raise PackageRefused(f"Beklenmeyen girdi: {name!r}")

            continue

        if relative[0] not in PACKAGE_NAMES or (
            (relative[0] in PACKAGE_FOLDERS)
            != (is_folder or len(relative) > 1)
        ):
            raise PackageRefused(f"Beklenmeyen girdi: {name!r}")

        keys = [
            "/".join(relative[:length]).casefold()
            for length in range(1, len(relative) + 1)
        ]
        *parents, key = keys

        if files.intersection(parents) or key in files:
            raise PackageRefused(f"Aynı yol iki kez: {name!r}")

        folders.update(parents)

        if is_folder:
            folders.add(key)
            continue

        if key in folders:
            raise PackageRefused(f"Aynı yol iki kez: {name!r}")

        files.add(key)
        entries.append((info, relative))

    if sum(info.file_size for info, _ in entries) > _MAX_UNPACKED_BYTES:
        raise PackageRefused("Paket açıldığında çok büyük.")

    required = {EXE_NAME.casefold(), PACKAGE_LIST.casefold()}

    if not required <= files:
        raise PackageRefused("Pakette zorunlu dosyalar eksik.")

    return entries


def _extract(
    archive: zipfile.ZipFile,
    entries: Entries,
    target: Path,
    report: Callable[[int], None],
    token: CancellationToken,
) -> None:
    total = max(sum(info.file_size for info, _ in entries), 1)
    done = 0

    for info, relative in entries:
        destination = target.joinpath(*relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        written = 0

        with archive.open(info) as source, destination.open("xb") as output:
            while chunk := source.read(_CHUNK_BYTES):
                token.raise_if_cancelled()
                written += len(chunk)

                # Bildirilen boyuttan fazlası diske yazılmaz.
                if written > info.file_size:
                    break

                output.write(chunk)

        if written != info.file_size:
            raise PackageRefused(f"Boyut tutmuyor: {info.orig_filename!r}")

        done += written
        report(done * 100 // total)


def _listed_files(root: Path) -> set[str]:
    """Kurulu sürümün kendi dosyaları (büyük/küçük harf ayrımsız)."""
    try:
        text = (root / PACKAGE_LIST).read_text(encoding="utf-8-sig")

    except (OSError, UnicodeError) as error:
        raise PackageRefused("Paket dosya listesi okunamadı.") from error

    return {
        "/".join(_safe_parts(line)).casefold()
        for line in text.splitlines()
        if line
    }


def _raise(error: OSError) -> None:
    raise error


def _user_files(
    root: Path, listed: set[str], folders: set[str]
) -> list[Path]:
    """Paket klasörlerine kullanıcının eklediği dosyaların göreli yolları."""
    found: list[Path] = []

    for folder in folders:
        start = root / folder

        if not start.exists():
            continue

        if is_link(start):
            raise PackageRefused(f"Bağlantı klasörü: {folder}")

        for current, names, files in os.walk(start, onerror=_raise):
            # Bağın hedefi taşınamaz; böyle bir klasör elle güncellenir.
            if any(is_link(Path(current, name)) for name in names + files):
                raise PackageRefused(f"Bağlantı içeren klasör: {current}")

            names[:] = [name for name in names if name != _IGNORED_FOLDER]

            for name in files:
                relative = Path(current, name).relative_to(root)

                if relative.as_posix().casefold() not in listed:
                    found.append(relative)

    return found


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size

    return sum(
        os.path.getsize(os.path.join(current, name))
        for current, _names, files in os.walk(path, onerror=_raise)
        for name in files
    )


def _build(
    archive_path: Path,
    root: Path,
    top_folder: str,
    report: Callable[[int], None],
    token: CancellationToken,
) -> None:
    listed = _listed_files(root)
    new = root / WORK_FOLDER / NEW_FOLDER
    run = root / WORK_FOLDER / RUN_FOLDER

    with zipfile.ZipFile(archive_path) as archive:
        entries = _package_entries(archive, top_folder)
        folders = {parts[0] for _, parts in entries}.intersection(
            PACKAGE_FOLDERS
        )
        kept = _user_files(root, listed, folders)
        # Açılan paket, yardımcının kopyası ve korunan dosyalar.
        needed = (
            sum(info.file_size for info, _ in entries)
            + _size(root / EXE_NAME)
            + _size(root / INTERNAL_FOLDER)
            + sum(_size(root / relative) for relative in kept)
        )

        if shutil.disk_usage(root).free < needed:
            raise NotEnoughSpace

        _extract(archive, entries, new, report, token)

    def copy(source: str, target: str) -> None:
        token.raise_if_cancelled()
        shutil.copy2(source, target)

    for relative in kept:
        destination = free_path(new / relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        copy(root / relative, destination)

    # Değişimi yapacak yardımcı, taşınacak dosyaların dışından çalışır.
    shutil.copytree(
        root / INTERNAL_FOLDER, run / INTERNAL_FOLDER, copy_function=copy
    )
    copy(root / EXE_NAME, run / EXE_NAME)


def prepare_update(
    archive_path: Path,
    root: Path,
    top_folder: str,
    report: Callable[[int], None],
    token: CancellationToken,
) -> None:
    """Doğrulanmış ZIP'i `root` altında değişime hazırlar.

    İptal ve hatada çalışma klasörü kaldırılır.
    """
    if not remove_work_folder(root):
        raise PackageRefused("Çalışma klasörü kullanılamıyor.")

    try:
        _build(archive_path, root, top_folder, report, token)

    except OSError as error:
        remove_work_folder(root)

        if error.errno == errno.ENOSPC:
            raise NotEnoughSpace from error

        raise

    except (
        zipfile.BadZipFile,
        zlib.error,
        EOFError,
        NotImplementedError,
    ) as error:
        remove_work_folder(root)
        raise PackageRefused("Paket açılamadı.") from error

    except Exception:
        remove_work_folder(root)
        raise
