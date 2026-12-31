"""Uygulamanın Windows kimliği.

Ön sürüm (alpha, beta, RC) kararlı kurulumun yanında ayrı bir uygulama olarak
çalışır: klasörleri, ayarları ve güncelleme adları ayrıdır.
"""

from dataclasses import dataclass

from pdf_reme.presentation.app_info import APP_VERSION
from pdf_reme.shared import semver


@dataclass(frozen=True)
class AppIdentity:
    # Görünen ad; kurulum, veri ve ayar klasörlerinin adı da budur.
    name: str
    app_user_model_id: str
    installing_mutex: str
    waiting_mutex: str
    # Inno Setup AppId: kurulum, güncelleme ve kaldırma buna bağlanır.
    installer_guid: str


STABLE = AppIdentity(
    name="PDF-REME",
    app_user_model_id="PDF-REME.DesktopApp",
    installing_mutex="PDF-REME-Setup-Installing",
    waiting_mutex="PDF-REME-Update-Waiting",
    installer_guid="6F0B7C52-3D1A-4E0F-9B6A-8C2E5A41D7F3",
)
PREVIEW = AppIdentity(
    name="PDF-REME Preview",
    app_user_model_id="PDF-REME.Preview.DesktopApp",
    installing_mutex="PDF-REME-Preview-Setup-Installing",
    waiting_mutex="PDF-REME-Preview-Update-Waiting",
    installer_guid="4FF7F047-2FAD-47FB-9133-5E364C1A5340",
)


def identity_for(version: str) -> AppIdentity:
    return PREVIEW if semver.require(version).is_prerelease else STABLE


IDENTITY = identity_for(APP_VERSION)
