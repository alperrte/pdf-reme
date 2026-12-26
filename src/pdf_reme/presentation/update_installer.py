"""İndirilen kurulum dosyasını başlatır ve ne yaptığını izler."""

import ctypes
import os
import subprocess
from pathlib import Path

# İki ad da packaging/windows/PDF-REME.iss ile aynıdır.
# Kurulum, dosyaları değiştirmeye başlarken bunu oluşturur.
INSTALLING_MUTEX = "PDF-REME-Setup-Installing"
# Uygulama bunu kapanana kadar tutar; kurulum dosyalara ondan sonra dokunur.
WAITING_MUTEX = "PDF-REME-Update-Waiting"

_SYNCHRONIZE = 0x00100000
_ERROR_ACCESS_DENIED = 5


def _kernel32() -> ctypes.WinDLL:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenMutexW.argtypes = (
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_wchar_p,
    )
    kernel32.OpenMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = (
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_wchar_p,
    )
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)

    return kernel32


def _mutex_exists(name: str) -> bool:
    kernel32 = _kernel32()
    handle = kernel32.OpenMutexW(_SYNCHRONIZE, False, name)

    if handle:
        kernel32.CloseHandle(handle)
        return True

    # Yönetici olarak çalışan kurulumun nesnesine erişim kapalı olabilir.
    return ctypes.get_last_error() == _ERROR_ACCESS_DENIED


class SetupRun:
    """Başlatılmış kurulum.

    Yönetici izni reddedilirse ya da sihirbazdan vazgeçilirse kurulum,
    `is_installing()` hiç doğru olmadan sona erer.
    """

    def __init__(self, path: Path) -> None:
        # Kurulum yönetici iznini kendisi ister. Çalışma klasörü uygulamanın
        # klasörünü kilitlemesin; sonda açılan yeni sürüm de bu sürümün
        # PyInstaller değişkenlerini devralmasın.
        self._process = subprocess.Popen(
            [str(path)],
            cwd=path.parent,
            env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
        )
        self._waiting_mutex = _kernel32().CreateMutexW(
            None, False, WAITING_MUTEX
        )

    def is_installing(self) -> bool:
        return _mutex_exists(INSTALLING_MUTEX)

    def has_ended(self) -> bool:
        return self._process.poll() is not None

    def release(self) -> None:
        """Uygulama açık kalacak; kurulum artık onu beklemesin."""
        if self._waiting_mutex:
            _kernel32().CloseHandle(self._waiting_mutex)
            self._waiting_mutex = None
