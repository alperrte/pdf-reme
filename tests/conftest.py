"""Testleri boş bir kullanıcı profiline yönlendirir.

Uygulama, veritabanı modülü yüklenirken Belgeler altında klasör açar. Gerçek
profile dokunulmaması için ortam, hiçbir uygulama modülü yüklenmeden değişir;
testlerin başlattığı süreçler de aynı ortamı devralır. Kayıt defteri HOME'a
uymadığı için ayarlar ayrıca geçici klasöre alınır ve oturumun gerçek ayarlara
yazmadığı sonda denetlenir.
"""

import os
import sys
import tempfile

import pytest

_profile = tempfile.TemporaryDirectory(
    prefix="pdf-reme-tests-", ignore_cleanup_errors=True
)
os.environ.update(
    dict.fromkeys(
        ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"), _profile.name
    )
)
# Geliştiricinin kabuğunda tanımlı gerçek bir veritabanı kullanılmaz.
os.environ.pop("PDF_REME_DATABASE_URL", None)
# Ayarlar ve indirilenler (bkz. `local_data_override`).
os.environ["PDF_REME_LOCAL_DATA_DIR"] = _profile.name

_SETTINGS_KEYS = (r"Software\PDF-REME", r"Software\PDF-REME Preview")


def _registry_values(path: str) -> dict[str, object] | None:
    import winreg

    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
    except FileNotFoundError:
        return None

    with key:
        children, count, _ = winreg.QueryInfoKey(key)
        found = {
            name: value
            for name, value, _ in (
                winreg.EnumValue(key, index) for index in range(count)
            )
        }
        names = [winreg.EnumKey(key, index) for index in range(children)]

    return found | {name: _registry_values(rf"{path}\{name}") for name in names}


@pytest.fixture(autouse=True)
def _own_settings(monkeypatch):
    """Her test boş ayarlarla başlar; değişkeni alt süreçler de devralır."""
    monkeypatch.setenv(
        "PDF_REME_LOCAL_DATA_DIR", tempfile.mkdtemp(dir=_profile.name)
    )


@pytest.fixture(autouse=True, scope="session")
def _real_settings_stay_untouched():
    if sys.platform != "win32":
        yield
        return

    before = {path: _registry_values(path) for path in _SETTINGS_KEYS}
    yield
    after = {path: _registry_values(path) for path in _SETTINGS_KEYS}

    # Kullanıcının verisi çıktıya yazılmaz; yalnızca hangi anahtar olduğu söylenir.
    changed = [path for path in _SETTINGS_KEYS if before[path] != after[path]]
    assert not changed, (
        f"Gerçek ayarlar test sırasında değişti: {changed} "
        "(PDF-REME bu sırada açıksa kapatıp yeniden deneyin)"
    )
