import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import (
    QNetworkAccessManager,
    QNetworkReply,
    QNetworkRequest,
)

from pdf_reme.presentation.app_info import (
    APP_NAME,
    APP_VERSION,
    GITHUB_LATEST_API_URL,
    GITHUB_RELEASES_URL,
)
from pdf_reme.presentation.runtime_paths import (
    InstallationKind,
    installation_kind,
)

_TIMEOUT_MS = 8000
_MAX_PACKAGE_BYTES = 1024**3
_MAX_CHECKSUMS_BYTES = 64 * 1024
_MAX_REDIRECTS = 5
_HTTP_OK = 200
_HTTP_NOT_FOUND = 404
_CHECKSUMS_NAME = "SHA256SUMS.txt"
_VERSION_TAG = re.compile(r"v\d+\.\d+\.\d+", re.ASCII)
_DIGEST = re.compile(r"sha256:([0-9a-fA-F]{64})")
_CHECKSUM_LINE = re.compile(r"([0-9a-fA-F]{64}) [ *](.+)")
_SETUP_SUFFIX = "Setup.exe"
_PORTABLE_SUFFIX = "Portable.zip"
# Geliştirme kopyası kurulum yapmaz; iki paketi de indirmeye sunar.
_PACKAGE_SUFFIXES = {
    InstallationKind.INSTALLED: (_SETUP_SUFFIX,),
    InstallationKind.PORTABLE: (_PORTABLE_SUFFIX,),
    InstallationKind.SOURCE: (_SETUP_SUFFIX, _PORTABLE_SUFFIX),
}

STATUS_UP_TO_DATE = "up_to_date"
STATUS_UPDATE_AVAILABLE = "update_available"
STATUS_NO_RELEASE = "no_release"
# GitHub'a ulaşılamadı.
STATUS_OFFLINE = "offline"
# GitHub yanıt verdi ama sonuç okunamadı.
STATUS_ERROR = "error"


class PackageError(Enum):
    """Yeni sürüm var ama paketi otomatik indirilemiyor."""

    MISSING = "missing"
    UNVERIFIED = "unverified"


@dataclass(frozen=True)
class UpdatePackage:
    name: str
    url: str
    size: int
    sha256: str

    @property
    def is_setup(self) -> bool:
        return self.name.endswith(_SETUP_SUFFIX)


@dataclass(frozen=True)
class UpdateResult:
    status: str
    version: str = ""
    url: str = ""
    published: datetime | None = None
    # Ham yayın notu; arayüz dili sonradan değişebildiği için gösterirken
    # kısaltılır (bkz. release_notes).
    notes: str = ""
    packages: tuple[UpdatePackage, ...] = ()
    package_error: PackageError | None = None


def is_github_download_url(url: QUrl) -> bool:
    host = url.host()

    return url.scheme() == "https" and (
        host == "github.com" or host.endswith(".githubusercontent.com")
    )


def parse_version(text: str) -> tuple[int, ...]:
    """'v1.2.10' -> (1, 2, 10); '1.4.0-beta' -> (1, 4, 0)."""
    numbers: list[int] = []

    # Ön sürüm/derleme eki ('-beta.1', '+abc') sürüm sayılarına katılmaz.
    core = re.split(r"[-+]", text.strip().lstrip("vV"), maxsplit=1)[0]

    for part in core.split("."):
        match = re.match(r"\d+", part)

        if match is None:
            break

        numbers.append(int(match.group()))

    return tuple(numbers)


def is_newer(tag: str, current: str = APP_VERSION) -> bool:
    latest = parse_version(tag)

    if not latest:
        return False

    return latest > parse_version(current)


def _release_page(url: object) -> str:
    if isinstance(url, str) and url.startswith(f"{GITHUB_RELEASES_URL}/"):
        return url

    return GITHUB_RELEASES_URL


def _published(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))

    except ValueError:
        return None


def parse_checksums(body: bytes) -> dict[str, set[str]]:
    """`SHA256SUMS.txt`: dosya adı -> o ad için yazılmış özetler."""
    listed: dict[str, set[str]] = {}

    for line in body.decode("utf-8-sig", errors="replace").splitlines():
        match = _CHECKSUM_LINE.fullmatch(line)

        if match is not None:
            listed.setdefault(match[2], set()).add(match[1].lower())

    return listed


def _package(
    tag: str,
    assets: object,
    suffix: str,
    listed: dict[str, set[str]],
) -> UpdatePackage | PackageError:
    name = f"{APP_NAME}-{tag}-{suffix}"
    # İndirme adresi yanıttan alınmaz, sabit depodan kurulur.
    url = f"{GITHUB_RELEASES_URL}/download/{tag}/{name}"
    asset = next(
        (
            item
            for item in (assets if isinstance(assets, list) else [])
            if isinstance(item, dict) and item.get("name") == name
        ),
        None,
    )

    if asset is None or asset.get("browser_download_url") != url:
        return PackageError.MISSING

    size = asset.get("size")

    if type(size) is not int or not 0 < size <= _MAX_PACKAGE_BYTES:
        return PackageError.MISSING

    digest = _DIGEST.fullmatch(str(asset.get("digest")))
    hashes = {digest[1].lower()} if digest else set()
    hashes |= listed.get(name, set())

    # Hiç özet yoksa ya da kaynaklar çelişiyorsa paket doğrulanamaz.
    if len(hashes) != 1:
        return PackageError.UNVERIFIED

    return UpdatePackage(name, url, size, hashes.pop())


def _packages(
    tag: str,
    assets: object,
    kind: InstallationKind,
    checksums: bytes,
) -> tuple[tuple[UpdatePackage, ...], PackageError | None]:
    listed = parse_checksums(checksums)
    packages: list[UpdatePackage] = []

    for suffix in _PACKAGE_SUFFIXES[kind]:
        package = _package(tag, assets, suffix, listed)

        if isinstance(package, PackageError):
            return (), package

        packages.append(package)

    return tuple(packages), None


def interpret_response(
    status_code: int,
    body: bytes,
    current: str = APP_VERSION,
    kind: InstallationKind | None = None,
    checksums: bytes = b"",
) -> UpdateResult:
    """GitHub 'releases/latest' yanıtını sonuca çevirir (ağ gerektirmez)."""
    if status_code == _HTTP_NOT_FOUND:
        return UpdateResult(STATUS_NO_RELEASE)

    if status_code != _HTTP_OK:
        return UpdateResult(STATUS_ERROR)

    try:
        payload = json.loads(body.decode("utf-8"))
        tag = str(payload["tag_name"])

    except (ValueError, KeyError, TypeError):
        return UpdateResult(STATUS_ERROR)

    # Yalnızca tam 'vX.Y.Z' etiketli, kararlı yayınlar sunulur.
    if (
        payload.get("draft")
        or payload.get("prerelease")
        or not _VERSION_TAG.fullmatch(tag)
    ):
        return UpdateResult(STATUS_UP_TO_DATE, version=current)

    version = tag.removeprefix("v")

    if not is_newer(tag, current):
        return UpdateResult(STATUS_UP_TO_DATE, version=version)

    packages, package_error = _packages(
        tag, payload.get("assets"), kind or installation_kind(), checksums
    )

    return UpdateResult(
        STATUS_UPDATE_AVAILABLE,
        version=version,
        url=_release_page(payload.get("html_url")),
        published=_published(payload.get("published_at")),
        notes=str(payload.get("body") or ""),
        packages=packages,
        package_error=package_error,
    )


def _request(url: QUrl) -> QNetworkRequest:
    request = QNetworkRequest(url)
    request.setRawHeader(b"User-Agent", f"{APP_NAME}/{APP_VERSION}".encode())
    request.setTransferTimeout(_TIMEOUT_MS)

    return request


class UpdateChecker(QObject):
    """GitHub'daki son yayını sorgular.

    Yalnızca `check()` çağrıldığında (kullanıcı düğmesi ya da 'açılışta
    denetle' ayarı) istek atılır: son yayının bilgisi, yeni sürüm varsa
    ayrıca o yayının `SHA256SUMS.txt` dosyası. Kullanıcıya dair veri
    gönderilmez.
    """

    finished = Signal(object)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        api_url: str = GITHUB_LATEST_API_URL,
        releases_url: str = GITHUB_RELEASES_URL,
        allows_url: Callable[[QUrl], bool] = is_github_download_url,
        current_version: str = APP_VERSION,
        kind: InstallationKind | None = None,
    ) -> None:
        super().__init__(parent)

        self._manager = QNetworkAccessManager(self)
        self._api_url = api_url
        self._releases_url = releases_url
        self._allows_url = allows_url
        self._current_version = current_version
        self._kind = kind
        self._reply: QNetworkReply | None = None
        # Yayın yanıtı; doluyken süren istek özet dosyasınındır.
        self._release: bytes | None = None
        self._redirects = 0

    @property
    def is_running(self) -> bool:
        return self._reply is not None

    def check(self) -> None:
        if self._reply is not None:
            return

        request = _request(QUrl(self._api_url))
        request.setRawHeader(b"Accept", b"application/vnd.github+json")
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.SameOriginRedirectPolicy,
        )

        self._send(request)

    def abort(self) -> None:
        reply, self._reply = self._reply, None
        self._release = None

        if reply is not None:
            reply.finished.disconnect(self._on_finished)
            reply.abort()
            reply.deleteLater()

    def _send(self, request: QNetworkRequest) -> None:
        self._reply = self._manager.get(request)
        self._reply.finished.connect(self._on_finished)

    def _on_finished(self) -> None:
        reply, self._reply = self._reply, None

        if reply is None:
            return

        reply.deleteLater()

        if self._release is None:
            self._on_release(reply)
        else:
            self._on_checksums(reply)

    def _interpret(
        self, status_code: int, body: bytes, checksums: bytes = b""
    ) -> UpdateResult:
        return interpret_response(
            status_code,
            body,
            current=self._current_version,
            kind=self._kind,
            checksums=checksums,
        )

    def _on_release(self, reply: QNetworkReply) -> None:
        status_code = reply.attribute(
            QNetworkRequest.Attribute.HttpStatusCodeAttribute
        )

        if status_code is None:
            self.finished.emit(UpdateResult(STATUS_OFFLINE))
            return

        body = bytes(reply.readAll())
        result = self._interpret(status_code, body)

        if result.status != STATUS_UPDATE_AVAILABLE:
            self.finished.emit(result)
            return

        self._release = body
        self._redirects = 0
        self._request_checksums(
            QUrl(
                f"{self._releases_url}/download/v{result.version}/"
                f"{_CHECKSUMS_NAME}"
            )
        )

    def _request_checksums(self, url: QUrl) -> None:
        if not self._allows_url(url):
            self._finish_release(b"")
            return

        request = _request(url)
        # Her yönlendirme izinli adres denetiminden geçsin.
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.ManualRedirectPolicy,
        )
        self._send(request)
        self._reply.downloadProgress.connect(self._limit_checksums)

    def _limit_checksums(self, received: int, total: int) -> None:
        if (
            max(received, total) > _MAX_CHECKSUMS_BYTES
            and self._reply is not None
        ):
            self._reply.abort()

    def _on_checksums(self, reply: QNetworkReply) -> None:
        target = reply.attribute(
            QNetworkRequest.Attribute.RedirectionTargetAttribute
        )

        if target is not None and self._redirects < _MAX_REDIRECTS:
            self._redirects += 1
            self._request_checksums(reply.url().resolved(target))
            return

        checksums = b""

        if (
            reply.error() == QNetworkReply.NetworkError.NoError
            and reply.attribute(
                QNetworkRequest.Attribute.HttpStatusCodeAttribute
            )
            == _HTTP_OK
        ):
            checksums = bytes(reply.readAll())

        # Özet dosyası alınamazsa paket yalnızca API'deki özetle doğrulanır.
        if len(checksums) > _MAX_CHECKSUMS_BYTES:
            checksums = b""

        self._finish_release(checksums)

    def _finish_release(self, checksums: bytes) -> None:
        release, self._release = self._release, None
        self.finished.emit(self._interpret(_HTTP_OK, release, checksums))
