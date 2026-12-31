"""Testleri boş bir kullanıcı profiline yönlendirir.

Uygulama, veritabanı modülü yüklenirken Belgeler altında klasör açar. Gerçek
profile dokunulmaması için ortam, hiçbir uygulama modülü yüklenmeden değişir;
testlerin başlattığı süreçler de aynı ortamı devralır.
"""

import os
import tempfile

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
