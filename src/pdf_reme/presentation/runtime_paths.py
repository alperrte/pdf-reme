import sys
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from pdf_reme.shared.paths.app_paths import local_data_override

# Inno Setup'ın kurulum klasörüne yazdığı kaldırıcı.
_UNINSTALLER_NAME = "unins000.exe"


class InstallationKind(Enum):
    INSTALLED = "installed"
    PORTABLE = "portable"
    SOURCE = "source"


def application_root() -> Path:
    """Uygulamanın kök klasörü.

    Paketlenmiş (PyInstaller) ortamda `PDF-REME.exe`'nin bulunduğu klasör;
    geliştirmede proje kökü. Portable dağıtımda `runtime/` klasörü burada
    durur ve `_internal/` (uygulama dosyaları) ile mantıksal olarak ayrıdır.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent

    return Path(__file__).resolve().parents[3]


def installation_kind() -> InstallationKind:
    if not getattr(sys, "frozen", False):
        return InstallationKind.SOURCE

    if (application_root() / _UNINSTALLER_NAME).is_file():
        return InstallationKind.INSTALLED

    return InstallationKind.PORTABLE


def _local_dir(location: QStandardPaths.StandardLocation) -> Path:
    return local_data_override() or Path(
        QStandardPaths.writableLocation(location)
    )


def updates_dir() -> Path:
    """İndirilen kurulum dosyalarının kullanıcıya özel klasörü."""
    return (
        _local_dir(QStandardPaths.StandardLocation.AppLocalDataLocation)
        / "updates"
    )


def downloads_dir() -> Path:
    return _local_dir(QStandardPaths.StandardLocation.DownloadLocation)


def bundled_libreoffice_dir() -> Path | None:
    """Portable paketle gelen LibreOffice klasörü; yoksa None.

    Beklenen yerleşim: `<kök>/runtime/libreoffice/program/soffice.exe`.
    None dönerse `OfficeToPdfService` sistemde kurulu LibreOffice'i
    (standart konumlar, ardından PATH) arar.
    """
    runtime_dir = application_root() / "runtime" / "libreoffice"

    program_dir = runtime_dir / "program"

    for executable in ("soffice.exe", "soffice.com", "soffice"):
        if (program_dir / executable).is_file():
            return runtime_dir

    return None
