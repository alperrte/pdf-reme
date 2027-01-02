import os
import sys
from pathlib import Path

from pdf_reme.shared.app_identity import IDENTITY

LOCAL_DATA_ENV = "PDF_REME_LOCAL_DATA_DIR"


def get_app_data_dir() -> Path:
    if sys.platform == "win32":
        return Path.home() / "Documents" / IDENTITY.name

    if sys.platform.startswith("linux"):
        return Path.home() / "Documents" / IDENTITY.name

    raise RuntimeError(
        f"Desteklenmeyen işletim sistemi: {sys.platform}"
    )


def local_data_override() -> Path | None:
    """Ayarlar ve indirilenler için istenen klasör; istenmediyse None.

    Kayıt defteri ve Windows'un bilinen klasörleri HOME'a uymaz. Deneme
    profiliyle çalıştırılan uygulama, açtığı süreçlerle birlikte bu ortam
    değişkeni sayesinde kullanıcının gerçek ayarlarına dokunmaz.
    """
    folder = os.environ.get(LOCAL_DATA_ENV)

    return Path(folder) if folder else None


class AppPaths:
    def __init__(self) -> None:
        self.data_dir = get_app_data_dir()

        self.database_dir = self.data_dir / "database"

        self.library_dir = self.data_dir / "library"
        self.imported_dir = self.library_dir / "imported"
        self.generated_dir = self.library_dir / "generated"
        self.imported_pdf_dir = self.imported_dir / "pdf"
        self.imported_word_dir = self.imported_dir / "word"
        self.imported_powerpoint_dir = self.imported_dir / "powerpoint"
        self.imported_excel_dir = self.imported_dir / "excel"
        self.imported_images_dir = self.imported_dir / "images"
        self.thumbnails_dir = self.data_dir / "thumbnails"
        self.sessions_dir = self.data_dir / "sessions"
        self.autosave_dir = self.data_dir / "autosave"
        self.cache_dir = self.data_dir / "cache"
        self.temp_dir = self.data_dir / "temp"
        self.trash_dir = self.data_dir / "trash"
        self.backups_dir = self.data_dir / "backups"
        self.logs_dir = self.data_dir / "logs"

        self.database_file = self.database_dir / "pdf_reme.db"

    def ensure_directories(self) -> None:
        directories = [
            self.data_dir,
            self.database_dir,
            self.library_dir,
            self.imported_dir,
            self.generated_dir,
            self.thumbnails_dir,
            self.sessions_dir,
            self.autosave_dir,
            self.cache_dir,
            self.temp_dir,
            self.trash_dir,
            self.backups_dir,
            self.logs_dir,
            self.imported_pdf_dir,
            self.imported_word_dir,
            self.imported_powerpoint_dir,
            self.imported_excel_dir,
            self.imported_images_dir,
        ]

        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)