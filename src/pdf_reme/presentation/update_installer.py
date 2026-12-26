"""İndirilen güncellemeyi başlatır ve ne yaptığını izler."""

from pathlib import Path

from pdf_reme.infrastructure.updates.system import (
    INSTALLING_MUTEX,
    WAITING_MUTEX,
    close_handle,
    create_mutex,
    launch,
    mutex_exists,
)

_SETUP_ARGUMENTS = ("/SILENT", "/SP-", "/NORESTART", "/APPUPDATE=1")
# Uygulama dili -> PDF-REME.iss [Languages] adı.
_SETUP_LANGUAGES = {"tr": "turkish", "en": "english"}


def setup_command(path: Path, language: str) -> list[str]:
    return [
        str(path),
        *_SETUP_ARGUMENTS,
        f"/LANG={_SETUP_LANGUAGES[language]}",
    ]


class UpdaterRun:
    """Başlatılmış güncelleyici: kurulum ya da taşınabilir yardımcı.

    Yönetici izni reddedilirse ya da güncelleyici vazgeçerse süreç,
    `is_installing()` hiç doğru olmadan sona erer.
    """

    def __init__(self, command: list[str], cwd: Path) -> None:
        # Güncelleyici bunu aramadan önce hazır olmalı.
        self._waiting_mutex = create_mutex(WAITING_MUTEX)

        # Kurulum yönetici iznini kendisi ister.
        try:
            self._process = launch(command, cwd)

        except OSError:
            self.release()
            raise

    def is_installing(self) -> bool:
        return mutex_exists(INSTALLING_MUTEX)

    def has_ended(self) -> bool:
        return self._process.poll() is not None

    def release(self) -> None:
        """Uygulama açık kalacak; güncelleyici artık onu beklemesin."""
        if self._waiting_mutex:
            close_handle(self._waiting_mutex)
            self._waiting_mutex = None
