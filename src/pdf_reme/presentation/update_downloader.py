"""Güncelleme paketini indirir, boyutunu ve SHA-256 özetini doğrular."""

import errno
import hashlib
import os
import shutil
from collections.abc import Callable
from contextlib import suppress
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import (
    QNetworkAccessManager,
    QNetworkReply,
    QNetworkRequest,
)

from pdf_reme.infrastructure.updates.workspace import free_path
from pdf_reme.presentation.app_info import APP_NAME, APP_VERSION
from pdf_reme.presentation.update_checker import (
    UpdatePackage,
    is_github_download_url,
)

_INACTIVITY_TIMEOUT_MS = 30_000
_MAX_REDIRECTS = 5
_CHUNK_BYTES = 64 * 1024
_READ_BUFFER_BYTES = 1024 * 1024
_HTTP_OK = 200
_PART_SUFFIX = ".part"


class DownloadError(Enum):
    CONNECTION = "connection"
    NO_SPACE = "space"
    VERIFICATION = "verification"
    WRITE = "write"


def remove_leftover_downloads(folder: Path) -> None:
    """Önceki açılışlardan kalan paketleri siler; kullanımdaki dosya kalır."""
    for path in folder.glob(f"{APP_NAME}-*"):
        with suppress(OSError):
            path.unlink()


def _write_error(error: OSError) -> DownloadError:
    if error.errno == errno.ENOSPC:
        return DownloadError.NO_SPACE

    return DownloadError.WRITE


def move_to_folder(path: Path, folder: Path) -> Path:
    """`path`i `folder`a taşır; aynı adlı dosya ezilmez, yarım kopya kalmaz."""
    folder.mkdir(parents=True, exist_ok=True)
    target = free_path(folder / path.name)

    try:
        shutil.move(path, target)

    except OSError:
        with suppress(OSError):
            target.unlink(missing_ok=True)

        raise

    return target


class UpdateDownloader(QObject):
    """Aynı anda tek bir paketi `<ad>.part` üzerinden indirir.

    Dosya ancak boyutu ve özeti tutarsa asıl adını alır; iptal ve hatada
    yarım dosya silinir.
    """

    progressed = Signal(object)
    succeeded = Signal(object)
    failed = Signal(object)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        allows_url: Callable[[QUrl], bool] = is_github_download_url,
        timeout_ms: int = _INACTIVITY_TIMEOUT_MS,
    ) -> None:
        super().__init__(parent)
        self._manager = QNetworkAccessManager(self)
        self._allows_url = allows_url
        self._timeout_ms = timeout_ms
        self._reply: QNetworkReply | None = None
        self._file = None
        self._part: Path | None = None

    @property
    def is_running(self) -> bool:
        return self._part is not None

    def start(
        self,
        package: UpdatePackage,
        folder: Path,
        *,
        keep_existing: bool,
    ) -> bool:
        """İndirmeyi başlatır; süren bir indirme varsa False döner.

        `keep_existing`: aynı adlı dosya ezilmez, yenisine " (1)" eklenir.
        """
        if self.is_running:
            return False

        self._package = package
        self._target = folder / package.name
        self._keep_existing = keep_existing
        self._part = folder / f"{package.name}{_PART_SUFFIX}"
        self._digest = hashlib.sha256()
        self._received = 0
        self._redirects = 0

        try:
            folder.mkdir(parents=True, exist_ok=True)

            if shutil.disk_usage(folder).free < package.size:
                self._fail(DownloadError.NO_SPACE)
                return True

            self._file = self._part.open("wb")

        except OSError as error:
            self._fail(_write_error(error))
            return True

        self._request(QUrl(package.url))
        return True

    def cancel(self) -> None:
        if self.is_running:
            self._discard()

    def _request(self, url: QUrl) -> None:
        if not self._allows_url(url):
            self._fail(DownloadError.VERIFICATION)
            return

        request = QNetworkRequest(url)
        request.setRawHeader(
            b"User-Agent", f"{APP_NAME}/{APP_VERSION}".encode("ascii")
        )
        request.setRawHeader(b"Accept-Encoding", b"identity")
        # Her yönlendirme izinli adres denetiminden geçsin.
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.ManualRedirectPolicy,
        )
        # Toplam süre değil, veri gelmeyen süre sınırlanır.
        request.setTransferTimeout(self._timeout_ms)

        self._reply = self._manager.get(request)
        self._reply.setReadBufferSize(_READ_BUFFER_BYTES)
        self._reply.readyRead.connect(self._on_ready_read)
        self._reply.finished.connect(self._on_finished)

    def _status(self) -> int | None:
        return self._reply.attribute(
            QNetworkRequest.Attribute.HttpStatusCodeAttribute
        )

    def _on_ready_read(self) -> None:
        if self._status() != _HTTP_OK:
            self._reply.readAll()
            return

        while chunk := self._reply.read(_CHUNK_BYTES).data():
            self._received += len(chunk)

            if self._received > self._package.size:
                self._fail(DownloadError.VERIFICATION)
                return

            try:
                self._file.write(chunk)

            except OSError as error:
                self._fail(_write_error(error))
                return

            self._digest.update(chunk)

        self.progressed.emit(self._received)

    def _on_finished(self) -> None:
        reply = self._reply
        target = reply.attribute(
            QNetworkRequest.Attribute.RedirectionTargetAttribute
        )

        if target is not None:
            self._redirects += 1

            if self._redirects > _MAX_REDIRECTS:
                self._fail(DownloadError.CONNECTION)
                return

            self._release_reply()
            self._request(reply.url().resolved(target))
            return

        if (
            reply.error() != QNetworkReply.NetworkError.NoError
            or self._status() != _HTTP_OK
        ):
            self._fail(DownloadError.CONNECTION)
            return

        # Arabellekte kalan veri.
        self._on_ready_read()

        if not self.is_running:
            return

        if (
            self._received != self._package.size
            or self._digest.hexdigest() != self._package.sha256
        ):
            self._fail(DownloadError.VERIFICATION)
            return

        self._publish()

    def _publish(self) -> None:
        try:
            self._file.close()
            target = (
                free_path(self._target)
                if self._keep_existing
                else self._target
            )
            os.replace(self._part, target)

        except OSError as error:
            self._fail(_write_error(error))
            return

        self._release_reply()
        self._file = self._part = None
        self.succeeded.emit(target)

    def _release_reply(self) -> None:
        reply, self._reply = self._reply, None

        if reply is not None:
            reply.readyRead.disconnect(self._on_ready_read)
            reply.finished.disconnect(self._on_finished)
            reply.abort()
            reply.deleteLater()

    def _discard(self) -> None:
        self._release_reply()

        if self._file is not None:
            with suppress(OSError):
                self._file.close()

        with suppress(OSError):
            self._part.unlink(missing_ok=True)

        self._file = self._part = None

    def _fail(self, error: DownloadError) -> None:
        self._discard()
        self.failed.emit(error)
