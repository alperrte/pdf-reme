# -*- mode: python ; coding: utf-8 -*-
#
# PDF-REME Windows paketleme tanımı (onedir + windowed).
#
# Proje kökünden çalıştırılır:
#   python -m PyInstaller --noconfirm --clean packaging/windows/PDF-REME.spec
#
# Tüm yollar bu spec dosyasının konumundan (SPECPATH) hesaplanır; böylece
# komut hangi klasörden çalıştırılırsa çalıştırılsın ve proje nereye
# taşınırsa taşınsın aynı sonucu verir.
import sys
from datetime import datetime, timezone
from importlib.metadata import distribution, distributions
from pathlib import Path, PurePosixPath

from PyInstaller.utils.hooks import collect_all
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

# SPECPATH: PyInstaller'ın sağladığı, spec dosyasının bulunduğu klasör.
SPEC_DIR = Path(SPECPATH).resolve()
PROJECT_ROOT = SPEC_DIR.parents[1]
SRC_DIR = PROJECT_ROOT / "src"
PACKAGE_DIR = SRC_DIR / "pdf_reme"
RESOURCES_DIR = PACKAGE_DIR / "resources"
ENTRY_POINT = PROJECT_ROOT / "start_app.py"
APP_ICON = SPEC_DIR / "PDF-REME.ico"
LICENSES_DIR = SPEC_DIR / "licenses"

# Qt'nin tekerlekleri yalnizca ticari lisansin atfini icerir. PDF-REME Qt'yi
# LGPL-3.0 ile dagitir; metinler licenses/Qt altindadir.
QT_DISTRIBUTIONS = (
    "PySide6",
    "PySide6_Addons",
    "PySide6_Essentials",
    "PySide6_Pdf",
    # Kendi dosyasi pakete girmez; ortak PySide6/__init__.py'yi o da listeler.
    "PySide6_WebEngine",
    "shiboken6",
)
QT_COMMERCIAL_LICENSE = ("LicenseRef-Qt-Commercial.txt",)

# APP_VERSION tek gerçek kaynak: EXE surum bilgisi buradan uretilir, .spec
# icinde ayrica tekrarlanmaz.
sys.path.insert(0, str(SRC_DIR))
from pdf_reme.presentation.app_info import APP_VERSION  # noqa: E402
from pdf_reme.shared import semver  # noqa: E402
from pdf_reme.shared.app_identity import IDENTITY  # noqa: E402

# Yalnizca README/GitHub gorselleri; uygulama calisma zamaninda bunlara
# hic erismez.
EXCLUDED_RESOURCES = {
    RESOURCES_DIR / "images" / "app_images",
    RESOURCES_DIR / "images" / "git_images",
    RESOURCES_DIR / "images" / "pdf-reme-logo.jpeg",
}

# Diger kutuphanelerin "varsa" yukledigi, uygulamanin kullanmadigi moduller.
# Ag erisimi Windows'un kendi TLS katmanindadir (Qt schannel); Python'un ssl
# modulu gerekmez.
EXCLUDED_MODULES = [
    "PIL.AvifImagePlugin",
    "PIL._avif",
    "PySide6.QtDataVisualization",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "_distutils_hack",
    "_ssl",
    "fontTools",
    "pikepdf.pdfa",
    "setuptools",
    "ssl",
    "tkinter",
]

# Bkz. presentation/icons.py::ICON_FONT_PREFIXES.
ICON_FONTS_DIR = PurePosixPath("qtawesome/fonts")
USED_ICON_FONTS = ("fontawesome5-regular", "fontawesome5-solid")

# collect_all modulun kaynagini ve veri dosyalarini da toplar; bkz.
# EXCLUDED_MODULES.
PDFA_DIR = PurePosixPath("pikepdf/pdfa")

# Qt'nin kendiliginden toplanan, widget arayuzunde kullanilmayan parcalari ve
# OpenCV'nin video eklentisi (LGPL FFmpeg).
EXCLUDED_BINARY_PREFIXES = (
    "opencv_videoio_ffmpeg",
    "opengl32sw",
    "qcertonlybackend",
    "qdirect2d",
    "qminimal",
    "qopensslbackend",
    "qt6datavisualization",
    "qt6opengl",
    "qt6qml",
    "qt6quick",
    "qt6virtualkeyboard",
    "qtuiotouchplugin",
    "qtvirtualkeyboardplugin",
)


def _is_excluded(path: Path) -> bool:
    return any(
        excluded == path or excluded in path.parents
        for excluded in EXCLUDED_RESOURCES
    )


def _is_unused_binary(name: str) -> bool:
    return Path(name).name.lower().startswith(EXCLUDED_BINARY_PREFIXES)


def _is_unused_data(name: str) -> bool:
    """Qt cevirileri, PDF/A dosyalari ve kullanilmayan ikon yazi tipleri."""
    path = PurePosixPath(name.replace("\\", "/"))

    return (
        path.suffix == ".qm"
        or path.is_relative_to(PDFA_DIR)
        or (
            path.parent == ICON_FONTS_DIR
            and not path.name.startswith(USED_ICON_FONTS)
        )
    )


def _collect_resource_datas():
    entries = []
    for path in sorted(RESOURCES_DIR.rglob("*")):
        if path.is_dir() or _is_excluded(path):
            continue
        rel_dir = path.parent.relative_to(RESOURCES_DIR)
        dest_dir = PurePosixPath("pdf_reme/resources") / rel_dir
        entries.append((str(path), str(dest_dir)))
    return entries


def _is_license_file(file) -> bool:
    """`.dist-info` altindaki lisans, telif ve yazar dosyalari."""
    folder, *rest = file.parts

    return (
        folder.endswith(".dist-info")
        and file.name not in QT_COMMERCIAL_LICENSE
        and (
            rest[0] == "licenses"
            or file.name.upper().startswith(("LICENSE", "COPYING", "AUTHORS"))
        )
    )


def _license_datas(package):
    """Bir Python dagitiminin lisans metinleri: (hedef, kaynak, "DATA")."""
    name = package.metadata["Name"]
    entries = [
        (
            str(PurePosixPath("licenses", name, file.name)),
            str(file.locate()),
            "DATA",
        )
        for file in package.files or ()
        if _is_license_file(file)
    ]

    if not entries and name not in QT_DISTRIBUTIONS:
        raise SystemExit(f"{name} lisans dosyası bulunamadı.")

    return entries


def _collect_licenses(collected):
    """Pakete dosyasi giren her dagitimin ve Python'un lisans metinleri."""
    sources = {Path(entry[1]).resolve() for entry in collected if entry[1]}
    entries = [
        (
            "licenses/Python/LICENSE.txt",
            str(Path(sys.base_prefix) / "LICENSE.txt"),
            "DATA",
        )
    ]
    # Calistirici (bootloader) EXE'nin icindedir, dosya olarak gorunmez.
    entries += _license_datas(distribution("pyinstaller"))

    for package in distributions():
        if any(
            Path(file.locate()).resolve() in sources
            for file in package.files or ()
            if ".dist-info" not in file.parts[0]
        ):
            entries += _license_datas(package)

    entries += [
        (
            str(PurePosixPath("licenses", *path.relative_to(LICENSES_DIR).parts)),
            str(path),
            "DATA",
        )
        for path in sorted(LICENSES_DIR.rglob("*"))
        if path.is_file()
    ]

    return entries


# Dosya surumu sayisaldir; on surum asamasi dorduncu alandadir (bkz. semver).
VERSION_TUPLE = semver.require(APP_VERSION).windows_file_version
BUILD_YEAR = datetime.now(timezone.utc).year

# Uygulama, kaynaklarına `Path(__file__)` üzerinden `pdf_reme/resources`
# olarak ulaşır (bkz. __main__.py, i18n.py, sidebar.py, splash_screen.py).
# Frozen ortamda da aynı göreli yerleşimin korunması için hedef bu olmalı;
# yalnızca GitHub/README'e özgü görsel klasörleri (app_images, git_images)
# dışarıda bırakılır.
datas = _collect_resource_datas()
pikepdf_datas, binaries, hiddenimports = collect_all("pikepdf")
datas += pikepdf_datas
hiddenimports += ["PySide6.QtPdf", "PySide6.QtPdfWidgets"]

VERSION_INFO = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=VERSION_TUPLE,
        prodvers=VERSION_TUPLE,
        mask=0x3F,
        flags=0x0,
        OS=0x4,
        fileType=0x1,
        subtype=0x0,
        date=(0, 0),
    ),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "040904B0",
                    [
                        StringStruct("CompanyName", "Alper Temiz"),
                        StringStruct("FileDescription", IDENTITY.name),
                        StringStruct("FileVersion", APP_VERSION),
                        StringStruct("InternalName", IDENTITY.name),
                        StringStruct(
                            "LegalCopyright",
                            f"Copyright © {BUILD_YEAR} Alper Temiz",
                        ),
                        StringStruct("OriginalFilename", "PDF-REME.exe"),
                        StringStruct("ProductName", IDENTITY.name),
                        StringStruct("ProductVersion", APP_VERSION),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

a = Analysis(
    [str(ENTRY_POINT)],
    pathex=[str(SRC_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDED_MODULES,
    noarchive=False,
    optimize=0,
)
a.binaries = [
    entry for entry in a.binaries if not _is_unused_binary(entry[0])
]
a.datas = [entry for entry in a.datas if not _is_unused_data(entry[0])]
a.datas += _collect_licenses([*a.pure, *a.binaries, *a.datas])
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PDF-REME",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX Qt/PDF DLL'lerini bozabildiği için kapalı.
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(APP_ICON)],
    version=VERSION_INFO,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PDF-REME",
)
