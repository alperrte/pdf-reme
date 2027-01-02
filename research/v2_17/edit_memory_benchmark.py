"""V2-17: yoğun sayfada bir metin düzenlemesinin belleği ve süresi.

    python research/v2_17/edit_memory_benchmark.py TUR kod1/src [kod2/src …]

200.000 harfli sayfa okunur, başlığı değiştirilir, geri alınır ve kaydedilir.
Her ölçüm yeni bir süreçtedir; bellek, belge açılmadan öncekine eklenendir
(MiB). Kaydedilen sayfanın harfleri de özetlenir. Süreçler birlikte koşar;
süreler yaklaşıktır."""

import gc
import json
import os
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).parent))

from reader_benchmark import digest_of, memory, write_page

_KINDS = ("long", "separate")
_WORKERS = 4
# Gövdenin harfleri denetimin ölçemeyeceği kadar küçük; başlık düzenlenir.
_TITLE = "Edited title"


def _measure(path: Path) -> dict[str, object]:
    from pdf_reme.infrastructure.pdf.content.page_content_reader import (
        read_page_content,
    )
    from pdf_reme.infrastructure.pdf.editing.pdf_document_editor import (
        open_session,
    )
    from pdf_reme.infrastructure.pdf.opened_document import OpenedDocument

    gc.collect()
    before, _ = memory()
    result: dict[str, object] = {}

    def note(name: str, started: float) -> None:
        now, peak = memory()
        result[f"{name} s"] = round(perf_counter() - started, 2)
        result[f"{name} şimdi"] = round(now - before)
        result[f"{name} tepe"] = round(peak - before)

    with open_session(path) as session:
        started = perf_counter()
        page = session.page(session.order[0])
        note("oku", started)

        (selection,) = page.layout.find(_TITLE)
        del page
        started = perf_counter()
        session.replace(selection, _TITLE[::-1])
        note("düzenle", started)

        output = path.with_name("output.pdf")
        started = perf_counter()
        session.save_as(output)
        note("kaydet", started)

        started = perf_counter()
        session.undo()
        note("geri al", started)

    gc.collect()
    result["kalan"] = round(memory()[0] - before)

    with OpenedDocument.open(
        output, allow_encrypted=False, allow_signed=False
    ) as document:
        result["özet"] = digest_of(
            read_page_content(document, document.page_reference(0))
        )

    return result


def _run(source: str, kind: str) -> dict[str, object]:
    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        path = Path(folder) / f"{kind}.pdf"
        write_page(path, kind, _TITLE)
        done = subprocess.run(
            [sys.executable, __file__, "--measure", str(path)],
            check=False,
            env={**os.environ, "PYTHONPATH": source, "PYTHONUTF8": "1"},
            capture_output=True,
            encoding="utf-8",
        )

    if done.returncode:
        raise SystemExit(done.stderr)

    return json.loads(done.stdout)


def main(rounds: int, sources: list[str]) -> None:
    with ThreadPoolExecutor(_WORKERS) as pool:
        results = {
            (kind, source): [
                pool.submit(_run, source, kind) for _ in range(rounds)
            ]
            for kind in _KINDS
            for source in sources
        }

        for (kind, source), started in results.items():
            runs = [run.result() for run in started]
            print(kind, Path(source).parent.name or "çalışma", flush=True)

            for name, value in runs[0].items():
                values = [run[name] for run in runs]
                print(
                    f"  {name}:",
                    statistics.median(values)
                    if isinstance(value, int | float)
                    else sorted(set(values)),
                )


if __name__ == "__main__":
    if sys.argv[1] == "--measure":
        print(json.dumps(_measure(Path(sys.argv[2])), ensure_ascii=False))
    else:
        main(int(sys.argv[1]), sys.argv[2:])
