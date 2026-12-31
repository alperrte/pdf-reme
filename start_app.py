import ctypes
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
SRC_DIR = PROJECT_ROOT / "src"


if str(SRC_DIR) not in sys.path:
    sys.path.insert(
        0,
        str(SRC_DIR),
    )


from pdf_reme.infrastructure.updates.swap import apply_update
from pdf_reme.infrastructure.updates.workspace import APPLY_ARGUMENT
from pdf_reme.shared.app_identity import IDENTITY

if sys.platform == "win32":
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
        IDENTITY.app_user_model_id
    )

if __name__ == "__main__":
    # Güncelleme yardımcısı uygulamayı ve Qt'yi yüklemez; yüklerse taşıyacağı
    # dosyaları kendisi kilitler.
    if APPLY_ARGUMENT in sys.argv[1:]:
        raise SystemExit(apply_update(Path(sys.executable)))

    from pdf_reme.__main__ import main

    raise SystemExit(
        main()
    )