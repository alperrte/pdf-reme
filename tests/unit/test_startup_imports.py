"""Uygulama, kullanılmayan görüntü işleme kitaplıklarını yüklememeli."""

import subprocess
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2] / "src"


def _run(code: str) -> str:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=_SRC,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout.strip()


def test_startup_does_not_load_image_libraries():
    loaded = _run(
        "import sys\n"
        "import pdf_reme.presentation.windows.main_window\n"
        "print([name for name in ('numpy', 'cv2') if name in sys.modules])"
    )

    assert loaded.splitlines()[-1] == "[]"


def test_enhancement_limits_blas_threads_before_numpy_loads():
    threads = _run(
        "import os, sys\n"
        "os.environ.pop('OPENBLAS_NUM_THREADS', None)\n"
        "import pdf_reme.infrastructure.pdf.enhancement\n"
        "print('numpy' in sys.modules, os.environ['OPENBLAS_NUM_THREADS'])"
    )

    assert threads == "False 1"
