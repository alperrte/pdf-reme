import errno
import logging
import os
import re
import secrets
import shutil
import time
from collections.abc import Callable
from hashlib import file_digest
from pathlib import Path
from typing import ClassVar, TypeVar

from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)

logger = logging.getLogger(__name__)

_Result = TypeVar("_Result")
_DIGEST = "sha256"


class OutputPublisher:
    """Aday PDF'i hedefe atomik olarak ve var olanı ezmeden yayınlar."""

    _TEMP_PREFIX = ".pdf-reme-"
    _TEMP_SUFFIX = ".pdf"
    _TEMP_TOKEN_BYTES = 8
    _TEMP_NAME = re.compile(
        re.escape(_TEMP_PREFIX)
        + f"[0-9a-f]{{{_TEMP_TOKEN_BYTES * 2}}}"
        + re.escape(_TEMP_SUFFIX)
    )
    _TEMP_FLAGS = (
        os.O_CREAT
        | os.O_EXCL
        | os.O_WRONLY
        | getattr(os, "O_BINARY", 0)
    )
    # POSIX'te umask uygulanır.
    _TEMP_MODE = 0o666
    _STALE_TEMP_AGE_SECONDS = 60 * 60

    # Virüs tarayıcı ve eşitleme istemcisi kilitleri için toplam 2,55 sn.
    _RETRY_DELAYS_SECONDS = (0.05, 0.1, 0.2, 0.4, 0.8, 1.0)
    # ACCESS_DENIED, SHARING_VIOLATION, LOCK_VIOLATION
    _LOCK_WINERRORS = frozenset({5, 32, 33})
    # HANDLE_DISK_FULL, DISK_FULL
    _DISK_FULL_WINERRORS = frozenset({39, 112})
    _DISK_FULL_ERRNOS = frozenset({errno.ENOSPC, errno.EDQUOT})
    _PERMISSION_ERRNOS = frozenset({errno.EACCES, errno.EPERM})
    _HARD_LINK_ERRNOS = frozenset(
        {
            errno.EPERM,
            errno.EOPNOTSUPP,
            errno.ENOTSUP,
            errno.EXDEV,
            errno.ENOSYS,
            errno.EMLINK,
        }
    )

    _MESSAGES: ClassVar[dict[CompressionErrorReason, str]] = {
        CompressionErrorReason.OUTPUT_LOCKED: (
            "Çıktı yazılamadı: dosya başka bir program tarafından "
            "kullanılıyor veya erişime izin verilmiyor. Programı "
            "kapatıp yeniden deneyin."
        ),
        CompressionErrorReason.DISK_FULL: (
            "Çıktı yazılamadı: diskte yeterli boş alan yok."
        ),
        CompressionErrorReason.PERMISSION_DENIED: (
            "Çıktı yazılamadı: dosyaya veya klasöre erişim izniniz yok."
        ),
        CompressionErrorReason.HARD_LINK_UNSUPPORTED: (
            "Hedef klasörün dosya sistemi güvenli kaydetmeyi "
            "desteklemiyor. Başka bir klasör seçin."
        ),
        CompressionErrorReason.OUTPUT_WRITE_FAILED: (
            "Çıktı dosyası yazılamadı."
        ),
    }

    # Süreç boyunca silinemeyen geçici dosyalar.
    _undeleted_temps: ClassVar[set[Path]] = set()

    def __init__(
        self,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._sleep = sleep
        self._clock = clock

    def ensure_absent(
        self,
        output: Path,
    ) -> None:
        """Hedef (kırık bağ dahil) varsa FileExistsError yükseltir."""
        if os.path.lexists(output):
            raise self._output_exists(output)

    def publish(
        self,
        candidate: Path,
        output: Path,
        *,
        sha256: bytes | None = None,
    ) -> None:
        """`sha256` verilirse yalnızca özeti ona eşit olan içerik
        yayımlanır."""
        self.ensure_absent(output)

        directory = output.parent.absolute()

        try:
            directory.mkdir(parents=True, exist_ok=True)
            self._remove_leftovers(directory)
            temp = self._retry(
                lambda: self._write_temp(candidate, directory)
            )

            try:
                if sha256 is not None and sha256 != self._retry(
                    lambda: _sha256(temp)
                ):
                    raise self._failure(
                        CompressionErrorReason.OUTPUT_WRITE_FAILED
                    )

                self._retry(lambda: self._move(temp, output))
            finally:
                self._remove_temp(temp)
        except OSError as error:
            if (
                isinstance(error, FileExistsError)
                and os.path.lexists(output)
            ):
                raise self._output_exists(output) from error

            raise self._failure(self._reason_of(error)) from error

    def _write_temp(
        self,
        candidate: Path,
        directory: Path,
    ) -> Path:
        token = secrets.token_hex(self._TEMP_TOKEN_BYTES)
        temp = directory / (
            f"{self._TEMP_PREFIX}{token}{self._TEMP_SUFFIX}"
        )

        with open(candidate, "rb") as source:
            descriptor = os.open(
                temp,
                self._TEMP_FLAGS,
                self._TEMP_MODE,
            )

            try:
                with os.fdopen(descriptor, "wb") as target:
                    shutil.copyfileobj(source, target)
                    target.flush()
                    os.fsync(target.fileno())
                    written_size = os.fstat(target.fileno()).st_size

                if written_size != os.fstat(source.fileno()).st_size:
                    raise self._failure(
                        CompressionErrorReason.OUTPUT_WRITE_FAILED
                    )
            except BaseException:
                self._remove_temp(temp)
                raise

        return temp

    def _move(
        self,
        temp: Path,
        output: Path,
    ) -> None:
        # os.replace hedefi ezer. Windows'ta rename, POSIX'te
        # link ise hedef bu arada oluştuysa hata verir.
        if os.name == "nt":
            os.rename(temp, output)
            return

        try:
            os.link(temp, output)
        except OSError as error:
            if error.errno in self._HARD_LINK_ERRNOS:
                raise self._failure(
                    CompressionErrorReason.HARD_LINK_UNSUPPORTED
                ) from error

            raise

    def _remove_leftovers(
        self,
        directory: Path,
    ) -> None:
        for temp in tuple(self._undeleted_temps):
            self._remove_temp(temp)

        stale_before = self._clock() - self._STALE_TEMP_AGE_SECONDS

        try:
            with os.scandir(directory) as entries:
                stale_temps = [
                    Path(entry.path)
                    for entry in entries
                    if self._TEMP_NAME.fullmatch(entry.name)
                    and entry.is_file(follow_symlinks=False)
                    and entry.stat(follow_symlinks=False).st_mtime
                    < stale_before
                ]
        except OSError as error:
            # Temizlik yapılamaması yayını engellemez.
            logger.warning(
                "Eski geçici dosyalar aranamadı: %s (%s)",
                directory,
                type(error).__name__,
            )
            return

        for temp in stale_temps:
            self._remove_temp(temp)

    def _remove_temp(
        self,
        temp: Path,
    ) -> None:
        try:
            self._retry(lambda: temp.unlink(missing_ok=True))
        except OSError as error:
            # Asıl hatayı gölgelememek için yalnızca loglanır.
            self._undeleted_temps.add(temp)
            logger.warning(
                "Geçici dosya silinemedi: %s (%s)",
                temp,
                type(error).__name__,
            )
        else:
            self._undeleted_temps.discard(temp)

    def _retry(
        self,
        operation: Callable[[], _Result],
    ) -> _Result:
        for delay in self._RETRY_DELAYS_SECONDS:
            try:
                return operation()
            except OSError as error:
                if not self._is_locked(error):
                    raise

            self._sleep(delay)

        return operation()

    def _is_locked(
        self,
        error: OSError,
    ) -> bool:
        if os.name != "nt":
            return False

        winerror = getattr(error, "winerror", None)

        # open ve os.open C çalışma zamanından geçer; paylaşım
        # ihlali winerror olmadan yalnızca EACCES olarak görünür.
        if winerror is None:
            return error.errno == errno.EACCES

        return winerror in self._LOCK_WINERRORS

    @classmethod
    def is_disk_full(cls, error: OSError) -> bool:
        return (
            error.errno in cls._DISK_FULL_ERRNOS
            or getattr(error, "winerror", None) in cls._DISK_FULL_WINERRORS
        )

    def _reason_of(
        self,
        error: OSError,
    ) -> CompressionErrorReason:
        if self.is_disk_full(error):
            return CompressionErrorReason.DISK_FULL

        if self._is_locked(error):
            return CompressionErrorReason.OUTPUT_LOCKED

        if error.errno in self._PERMISSION_ERRNOS:
            return CompressionErrorReason.PERMISSION_DENIED

        return CompressionErrorReason.OUTPUT_WRITE_FAILED

    def _failure(
        self,
        reason: CompressionErrorReason,
    ) -> CompressionError:
        return CompressionError(reason, self._MESSAGES[reason])

    def _output_exists(
        self,
        output: Path,
    ) -> FileExistsError:
        return FileExistsError(f"Çıktı dosyası zaten var: {output}")


def _sha256(path: Path) -> bytes:
    with path.open("rb") as stream:
        return file_digest(stream, _DIGEST).digest()
