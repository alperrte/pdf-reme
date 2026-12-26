import json
import re
from dataclasses import dataclass
from datetime import datetime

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
_PACKAGE_TAG = re.compile(r"v\d+\.\d+\.\d+", re.ASCII)
_DIGEST = re.compile(r"sha256:([0-9a-fA-F]{64})")
_SETUP_SUFFIX = "Setup.exe"
_PACKAGE_SUFFIXES = {
    InstallationKind.INSTALLED: _SETUP_SUFFIX,
    InstallationKind.PORTABLE: "Portable.zip",
}

STATUS_UP_TO_DATE = "up_to_date"
STATUS_UPDATE_AVAILABLE = "update_available"
STATUS_NO_RELEASE = "no_release"
STATUS_ERROR = "error"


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
    package: UpdatePackage | None = None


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


def _package(
    tag: str,
    assets: object,
    kind: InstallationKind,
) -> UpdatePackage | None:
    """Bu kurulum türünün paketi; her alanı doğrulanamıyorsa None."""
    suffix = _PACKAGE_SUFFIXES.get(kind)

    if (
        suffix is None
        or not _PACKAGE_TAG.fullmatch(tag)
        or not isinstance(assets, list)
    ):
        return None

    name = f"{APP_NAME}-{tag}-{suffix}"
    # İndirme adresi yanıttan alınmaz, sabit depodan kurulur.
    url = f"{GITHUB_RELEASES_URL}/download/{tag}/{name}"

    for asset in assets:
        if not isinstance(asset, dict) or asset.get("name") != name:
            continue

        size = asset.get("size")
        digest = _DIGEST.fullmatch(str(asset.get("digest")))

        if (
            asset.get("browser_download_url") != url
            or type(size) is not int
            or not 0 < size <= _MAX_PACKAGE_BYTES
            or digest is None
        ):
            return None

        return UpdatePackage(name, url, size, digest[1].lower())

    return None


def interpret_response(
    status_code: int | None,
    body: bytes,
    current: str = APP_VERSION,
    kind: InstallationKind | None = None,
) -> UpdateResult:
    """GitHub 'releases/latest' yanıtını sonuca çevirir (ağ gerektirmez)."""
    if status_code == 404:
        return UpdateResult(STATUS_NO_RELEASE)

    if status_code != 200:
        return UpdateResult(STATUS_ERROR)

    try:
        payload = json.loads(body.decode("utf-8"))
        tag = str(payload["tag_name"])

    except (ValueError, KeyError, TypeError):
        return UpdateResult(STATUS_ERROR)

    if payload.get("draft") or payload.get("prerelease"):
        return UpdateResult(STATUS_UP_TO_DATE, version=current)

    version = tag.lstrip("vV")

    if not is_newer(tag, current):
        return UpdateResult(STATUS_UP_TO_DATE, version=version)

    return UpdateResult(
        STATUS_UPDATE_AVAILABLE,
        version=version,
        url=_release_page(payload.get("html_url")),
        published=_published(payload.get("published_at")),
        notes=str(payload.get("body") or ""),
        package=_package(
            tag, payload.get("assets"), kind or installation_kind()
        ),
    )


class UpdateChecker(QObject):
    """GitHub'daki son yayını sorgular.

    Yalnızca `check()` çağrıldığında (kullanıcı düğmesi ya da 'açılışta
    denetle' ayarı) tek bir GET isteği atılır; kullanıcıya dair veri
    gönderilmez.
    """

    finished = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

        self._manager = QNetworkAccessManager(self)
        self._reply: QNetworkReply | None = None

    @property
    def is_running(self) -> bool:
        return self._reply is not None

    def check(self) -> None:
        if self._reply is not None:
            return

        request = QNetworkRequest(QUrl(GITHUB_LATEST_API_URL))
        request.setRawHeader(b"Accept", b"application/vnd.github+json")
        request.setRawHeader(
            b"User-Agent", f"{APP_NAME}/{APP_VERSION}".encode()
        )
        request.setTransferTimeout(_TIMEOUT_MS)

        self._reply = self._manager.get(request)
        self._reply.finished.connect(self._on_finished)

    def abort(self) -> None:
        reply, self._reply = self._reply, None

        if reply is not None:
            reply.finished.disconnect(self._on_finished)
            reply.abort()
            reply.deleteLater()

    def _on_finished(self) -> None:
        reply, self._reply = self._reply, None

        if reply is None:
            return

        status_code = reply.attribute(
            QNetworkRequest.Attribute.HttpStatusCodeAttribute
        )

        if (
            reply.error() != QNetworkReply.NetworkError.NoError
            and status_code is None
        ):
            result = UpdateResult(STATUS_ERROR)
        else:
            result = interpret_response(
                status_code, bytes(reply.readAll())
            )

        reply.deleteLater()

        self.finished.emit(result)
