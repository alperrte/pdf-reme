"""V2-08: üretim motorunun aşama süreleri, tepe belleği ve iptal gecikmesi.

    PYTHONPATH=src python research/v2_08/benchmark.py [sayfa sayısı | belge.pdf …]

Her tur yeni bir süreçtir; tablo turların ortancasıdır. İptal gecikmesi, arka
arkaya iki iptal denetimi arasındaki en uzun süredir."""

import json
import statistics
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT / "research" / "v2_00"),
    str(ROOT / "scripts"),
]

from benchmark_compression import peak_memory_mb
from editing_poc import fixtures

from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.domain.document.geometry import Point
from pdf_reme.infrastructure.pdf.editing.pdf_document_editor import (
    PdfDocumentEditor,
)

_PAGE_COUNTS = (1, 100, 1000)
_RUNS = 3
_MIN_WORD = 4
_MILLISECONDS = 1000


class _Watch:
    """Aşama süreleri ve iptal denetimleri arasındaki en uzun aralık."""

    def __init__(self) -> None:
        self.stages: dict[str, float] = {}
        self.longest_gap = 0.0
        self._last = time.perf_counter()

    def check_cancelled(self) -> None:
        now = time.perf_counter()
        self.longest_gap = max(self.longest_gap, now - self._last)
        self._last = now

    def measure(self, name, action, *arguments, **options):
        started = self._last = time.perf_counter()
        result = action(*arguments, **options)
        self.check_cancelled()
        self.stages[name] = (self._last - started) * _MILLISECONDS

        return result


def _measure(path: Path) -> dict:
    watch = _Watch()
    check = {"check_cancelled": watch.check_cancelled}
    idle = peak_memory_mb()

    with (
        EditingSession(
            watch.measure("aç", PdfDocumentEditor.open, path)
        ) as session,
        TemporaryDirectory(prefix="pdf-reme-v2-") as folder,
    ):
        page = watch.measure("ilk analiz", session.page, 0, **check)
        watch.measure("yineleme", session.page, 0, **check)
        for word in page.layout.words:
            if (
                not isinstance(word.text, str)
                or len(word.text) < _MIN_WORD
                or not word.text.isalpha()
            ):
                continue

            corner, _, far, _ = word.glyphs[0].quad.corners
            middle = Point((corner.x + far.x) / 2, (corner.y + far.y) / 2)
            selection = watch.measure("seçim", page.layout.word_at, middle)

            try:
                watch.measure(
                    "değiştir",
                    session.replace,
                    selection,
                    word.text[1:] + word.text[0],
                    policy=FontPolicy.ALLOW_SUBSTITUTE,
                    **check,
                )
                break
            except EditRefusedError:
                continue

        watch.measure("geri al", session.undo)
        watch.measure("yinele", session.redo)
        watch.measure(
            "kaydet ve doğrula",
            session.save_as,
            Path(folder) / "output.pdf",
            **check,
        )

    return watch.stages | {
        "iptal gecikmesi": watch.longest_gap * _MILLISECONDS,
        "boşta MB": idle,
        "tepe MB": peak_memory_mb(),
    }


def _in_new_process(path: Path) -> dict:
    output = subprocess.run(
        [sys.executable, __file__, "--measure", str(path)],
        check=True,
        capture_output=True,
        encoding="utf-8",
    ).stdout

    return json.loads(output.splitlines()[-1])


def main(documents: list[str]) -> None:
    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        for document in documents or map(str, _PAGE_COUNTS):
            path = Path(document)

            if document.isdigit():
                path = fixtures.build(
                    Path(folder) / f"sentetik-{document}-sayfa.pdf",
                    fixtures.many_pages_document(int(document)),
                )

            runs = [_in_new_process(path) for _ in range(_RUNS)]
            medians = {
                name: round(statistics.median(run[name] for run in runs), 1)
                for name in runs[0]
            }
            print(path.name, json.dumps(medians, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--measure"]:
        print(json.dumps(_measure(Path(sys.argv[2]))))
    else:
        main(sys.argv[1:])
