"""Uygulama, kullanılmayan görüntü işleme kitaplıklarını yüklememeli."""

import subprocess
import sys
from pathlib import Path

import pytest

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


@pytest.mark.parametrize(
    "module",
    [
        "pdf_reme.infrastructure.pdf.bates.preview",
        "pdf_reme.infrastructure.pdf.color.gray_images",
        "pdf_reme.infrastructure.pdf.editing.pdf_document_editor",
        "pdf_reme.infrastructure.pdf.enhancement.page_enhancer",
        "pdf_reme.infrastructure.pdf.large_image_codec",
    ],
)
def test_blas_threads_are_limited_whichever_tool_loads_numpy_first(module):
    threads = _run(
        "import os\n"
        "import importlib.abc, sys\n"
        "os.environ.pop('OPENBLAS_NUM_THREADS', None)\n"
        "class Watch(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, name, path, target=None):\n"
        "        if name == 'numpy':\n"
        "            print(os.environ.get('OPENBLAS_NUM_THREADS'))\n"
        "sys.meta_path.insert(0, Watch())\n"
        f"import {module}"
    )

    assert threads == "1"
