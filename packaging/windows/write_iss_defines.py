"""PDF-REME.iss'in sürüm ve kimlik değerlerini APP_VERSION'dan üretir."""

import sys
from pathlib import Path

_DIRECTORY = Path(__file__).resolve().parent
sys.path.insert(0, str(_DIRECTORY.parents[1] / "src"))

from pdf_reme.presentation.app_info import APP_VERSION
from pdf_reme.shared import app_identity, semver

OUTPUT = _DIRECTORY / "AppVersion.generated.iss"


def iss_defines(version: str) -> str:
    identity = app_identity.identity_for(version)
    # Kurulum, diğer kimliğin klasörünü ezmemek için onu da bilmelidir.
    other = (
        app_identity.STABLE
        if identity == app_identity.PREVIEW
        else app_identity.PREVIEW
    )
    file_version = semver.require(version).windows_file_version
    values = {
        "AppVersion": version,
        "NumericVersion": ".".join(map(str, file_version)),
        "AppName": identity.name,
        "AppGuid": identity.installer_guid,
        "InstallingMutex": identity.installing_mutex,
        "WaitingMutex": identity.waiting_mutex,
        "OtherAppName": other.name,
        "OtherAppGuid": other.installer_guid,
    }

    return "".join(
        f'#define {name} "{value}"\n' for name, value in values.items()
    )


if __name__ == "__main__":
    OUTPUT.write_text(iss_defines(APP_VERSION), encoding="utf-8-sig")
    print(f"Surum dosyasi yazildi: {OUTPUT}")
