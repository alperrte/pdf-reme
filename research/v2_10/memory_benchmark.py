"""V2-10: görsel işlemlerinin belleği ve oturum bütçesi.

    PYTHONPATH=src python research/v2_10/memory_benchmark.py \
        [sonuc.json] [işin adında geçen metin]

Her işlem yeni bir süreçte ölçülür. `tepe`, işlem başlamadan önceki belleğe
eklenen en yüksek çalışma kümesidir; `kalan`, sonuç bırakılınca geri
verilmeyendir (MB)."""

import ctypes
import gc
import json
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(_ROOT / "research" / folder) for folder in ("v2_10", "v2_08", "v2_00")
] + [str(_ROOT / "scripts")]

from image_benchmark import _document, _encoded, _picture
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from pdf_reme.application.editing.image_layout import centered, moved, turned
from pdf_reme.application.editing.images import (
    ExportMode,
    ImageChange,
    ImageSelection,
)
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.domain.document.geometry import Point
from pdf_reme.infrastructure.pdf.editing.pdf_document_editor import (
    PdfDocumentEditor,
)
from pdf_reme.presentation.editor.image_drafts import ghost_of
from pdf_reme.presentation.editor.image_editing import pixels_of

_MB = 1024 * 1024
_SIZES = {
    "1 MP": (1200, 833),
    "8 MP": (3464, 2309),
    "24 MP": (6000, 4000),
    "62 MP": (9644, 6429),
}
_OPERATIONS = (
    "dosyadan ekle",
    "panodan ekle",
    "kopyala",
    "kopyala, dönük",
    "dışa aktar",
)
_STEPS = 50
_REOPENED = 10
# İşlemler tek çekirdekte çalışır; birbirlerini yavaşlatmazlar.
_WORKERS = 3


class _Counters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _memory() -> tuple[float, float]:
    """Çalışma kümesi ve tepesi, MB."""
    counters = _Counters(cb=ctypes.sizeof(_Counters))
    kernel, library = ctypes.windll.kernel32, ctypes.windll.psapi
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    library.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_Counters),
        wintypes.DWORD,
    ]
    library.GetProcessMemoryInfo(
        kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb
    )

    return counters.WorkingSetSize / _MB, counters.PeakWorkingSetSize / _MB


def _budget(editor: PdfDocumentEditor) -> float:
    return editor._main._budget.used / _MB


def _measured(action: Callable[[], object]) -> dict[str, float]:
    gc.collect()
    before, _ = _memory()
    started = perf_counter()
    result = action()
    elapsed = perf_counter() - started
    _, peak = _memory()
    del result
    gc.collect()
    after, _ = _memory()

    return {
        "ms": round(elapsed * 1000),
        "tepe": round(peak - before),
        "kalan": round(after - before),
    }


def _operation(name: str, path: Path, picture: Path) -> dict[str, float]:
    editor = PdfDocumentEditor.open(path)
    session = EditingSession(editor)
    page = session.order[0]

    def selection() -> ImageSelection:
        return ImageSelection(session.page(page).content.page, 0)

    def add(turns: int = 0) -> None:
        image = session.load_image(picture)
        session.insert_image(
            page,
            image,
            turned(
                centered(
                    (300, 300 * image.height / image.width), Point(300, 400)
                ),
                turns,
            ),
            allows_covering=True,
        )

    def copy() -> object:
        """Ctrl+C: belgedeki görsel ve panoya konan görünümü."""
        last = ImageSelection(selection().page, 1)

        return session.copy_image(last), ghost_of(session.visible_image(last))

    if name == "dosyadan ekle":
        return _measured(add)

    if name == "panodan ekle":
        pixels = QImage(str(picture))

        return _measured(lambda: session.load_image(pixels_of(pixels)))

    add(turns=name == "kopyala, dönük")
    target = picture.with_suffix(".png")

    return _measured(
        copy
        if name.startswith("kopyala")
        else lambda: session.export_image(
            ImageSelection(selection().page, 1), ExportMode.VISIBLE, target
        )
    )


def _sequence(name: str, path: Path, pictures: Path) -> dict[str, float]:
    editor = PdfDocumentEditor.open(path)
    session = EditingSession(editor)
    page = session.order[0]
    files = sorted(pictures.iterdir())
    results: dict[str, float] = {}

    def note(name: str, action: Callable[[], object]) -> None:
        results.update(
            {
                f"{name} {key}": value
                for key, value in _measured(action).items()
            }
        )
        results[f"{name} bütçe"] = round(_budget(editor), 1)

    def repeat(action: Callable[[], object]) -> Callable[[], None]:
        def run() -> None:
            for _ in range(_STEPS):
                action()

        return run

    def selection() -> ImageSelection:
        return ImageSelection(session.page(page).content.page, 0)

    def replace(file: Path) -> None:
        # Üst üste eklemenin tersine sayfanın çizim süresi sabit kalır.
        placement = session.page(page).images[0].placement
        session.change_image(
            selection(),
            ImageChange(placement, session.load_image(file)),
            allows_covering=True,
        )

    def shift() -> None:
        placement = session.page(page).images[0].placement
        session.change_image(
            selection(),
            ImageChange(moved(placement, 1, 0)),
            allows_covering=True,
        )

    def reopen() -> None:
        for _ in range(_REOPENED):
            current = EditingSession(PdfDocumentEditor.open(path))
            current.insert_image(
                current.order[0],
                current.load_image(files[0]),
                centered((200, 133), Point(300, 300)),
                allows_covering=True,
            )
            current.close()

    if name == "replace":
        note(
            f"{_STEPS} değiştirme", lambda: [replace(file) for file in files]
        )
        note(f"{_STEPS} geri al", repeat(session.undo))
        note(f"{_STEPS} yinele", repeat(session.redo))
        repeat(session.undo)()
        note("geri alınca yeni işlem", shift)
        session.close()
    else:
        note(f"{_STEPS} taşıma", repeat(shift))
        session.close()
        note(f"{_REOPENED} kapat-aç", reopen)

    results["süreç tepesi"] = round(_memory()[1])

    return results


def _child(*arguments: object) -> dict[str, float]:
    output = subprocess.run(
        [sys.executable, __file__, "--measure", *map(str, arguments)],
        check=True,
        capture_output=True,
        encoding="utf-8",
    ).stdout

    return json.loads(output.splitlines()[-1])


def _prepared(folder: Path) -> dict[str, tuple[object, ...]]:
    """Ölçümün adından alt sürecin girdilerine."""
    path = _document(folder / "kaynak.pdf", 1, 1)
    jobs = {}

    for name, size in _SIZES.items():
        picture = folder / f"{name}.jpg"
        picture.write_bytes(_encoded(_picture(size), "JPEG"))

        for operation in _OPERATIONS:
            jobs[f"{name}, {operation}"] = operation, path, picture

    pictures = folder / "gorseller"
    pictures.mkdir()
    # Her biri ayrı bir görsel: belgede paylaşılmaz.
    picture = _picture(_SIZES["1 MP"])

    for number in range(_STEPS):
        picture.putpixel((number, 0), (number, 0, 0))
        (pictures / f"{number:02}.jpg").write_bytes(_encoded(picture, "JPEG"))

    jobs["sıralı: değiştirme"] = "replace", path, pictures
    jobs["sıralı: taşıma"] = "move", path, pictures

    return jobs


def main(target: Path | None, wanted: str) -> None:
    with (
        TemporaryDirectory(prefix="pdf-reme-v2-") as folder,
        ThreadPoolExecutor(_WORKERS) as pool,
    ):
        jobs = {
            name: job
            for name, job in _prepared(Path(folder)).items()
            if wanted in name
        }
        # En uzun sürenler önce başlar.
        found = {
            name: pool.submit(_child, *jobs[name]) for name in reversed(jobs)
        }
        results = {name: found[name].result() for name in jobs}

    for name, values in results.items():
        print(f"{name:<24} {values}")

    if target:
        target.write_text(
            json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8"
        )


if __name__ == "__main__":
    if sys.argv[1:2] == ["--measure"]:
        sys.stdout.reconfigure(encoding="utf-8")
        application = QCoreApplication([])
        name, *paths = sys.argv[2:]
        source, picture = map(Path, paths)
        print(
            json.dumps(
                _sequence(name, source, picture)
                if picture.is_dir()
                else _operation(name, source, picture)
            )
        )
    else:
        output, wanted = (*sys.argv[1:], "", "")[:2]
        main(Path(output) if output else None, wanted)
