"""POC-08: aç, çiz, oku, değiştir, kaydet süreleri ve tepe bellek.

    python research/v2_00/benchmark.py [sayfa sayısı | belge.pdf …]

Soğuk ölçüm yeni bir süreçteki ilk çalıştırmadır (modül yükleme hariç), sıcak
ölçüm aynı süreçteki sonrakilerin ortancasıdır. Her soğuk ölçüm için süreç
yeniden açılır; uzun işlemler daha az tekrarlanır. İşletim sisteminin dosya
önbelleği boşaltılmaz: süreler diskin ilk okumasını içermez. Ölçümler sırayla
yapılır."""

import json
import platform
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

import pikepdf
from editing_poc import fixtures
from editing_poc.checks import check_text_edit
from editing_poc.editing import replace_text, save_edited
from editing_poc.engines import render_qt
from editing_poc.layout import page_items, text_lines
from editing_poc.reader import read_page

from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = Path(__file__).with_name("evidence") / "POC-08"
PAGE_COUNTS = (1, 100, 1000)
COLD_RUNS = 3
WARM_RUNS = 5
# Bu süreyi aşan işlem yeniden tekrarlanmaz.
BUDGET_SECONDS = 2.0
RENDER_SCALE = 2.0
MULTI_PAGES = 100
MIN_WORD = 4
MILLISECONDS = 1000


def open_and_count(path: Path) -> dict:
    with pikepdf.open(path) as pdf:
        return {"sayfa": len(pdf.pages)}


def open_viewer(path: Path) -> dict:
    with open_document(path) as document:
        return {"sayfa": document.pageCount()}


def render_first_page(path: Path) -> dict:
    height, width, _ = render_qt(path, 0, RENDER_SCALE).shape

    return {"piksel": f"{width}x{height}"}


def read_first_page(path: Path) -> dict:
    with pikepdf.open(path) as pdf:
        return {"harf": len(read_page(pdf, 0).glyphs)}


def analyse_first_page(path: Path) -> dict:
    with pikepdf.open(path) as pdf:
        content = read_page(pdf, 0)

        return {"öge": len(page_items(content.lines, content.glyphs))}


def analyse_many_pages(path: Path) -> dict:
    with pikepdf.open(path) as pdf:
        count = min(len(pdf.pages), MULTI_PAGES)

        for index in range(count):
            content = read_page(pdf, index)
            page_items(content.lines, content.glyphs)

    return {"okunan sayfa": count}


def edit_first_word(path: Path) -> dict:
    """İlk düzenlenebilir kelimeyi değiştirir; aşamaları ayrı ölçer."""
    marks = [time.perf_counter()]
    current: dict = {}

    def change(pdf: pikepdf.Pdf) -> None:
        marks.append(time.perf_counter())
        content = read_page(pdf, 0)
        text, glyphs = next(
            (text, glyphs)
            for line in text_lines(content.glyphs)
            for text, glyphs in line.words
            if len(text) >= MIN_WORD
            and text.isalpha()
            and not any(glyph.reasons for glyph in glyphs)
        )
        current.update(content=content, glyphs=glyphs, text=text[::-1])
        replace_text(pdf, content, glyphs, current["text"])
        marks.append(time.perf_counter())

    def check(candidate: Path) -> None:
        marks.append(time.perf_counter())
        check_text_edit(
            path,
            candidate,
            0,
            current["content"],
            current["glyphs"],
            current["text"],
        )
        marks.append(time.perf_counter())

    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        save_edited(path, Path(folder) / "output.pdf", change, check)

    stages = ("aç ve denetle", "oku ve değiştir", "kaydet", "çıktıyı denetle")

    return {
        name: round((after - before) * MILLISECONDS, 1)
        for name, before, after in zip(stages, marks, marks[1:])
    }


OPERATIONS: dict[str, Callable[[Path], dict]] = {
    "belgeyi aç (pikepdf)": open_and_count,
    "belgeyi aç (QtPdf)": open_viewer,
    "aç ve ilk sayfayı çiz": render_first_page,
    "aç ve ilk sayfanın akışını oku": read_first_page,
    "aç, oku ve düzenini çıkar": analyse_first_page,
    f"{MULTI_PAGES} sayfaya kadar oku ve düzenini çıkar": analyse_many_pages,
    "kelime değiştir, kaydet, denetle": edit_first_word,
}


def measure(name: str, path: Path) -> dict:
    """Bir süreçte bir işlem: ilk çalıştırma soğuk, kalanı sıcak."""
    # V1 ölçüm betiğindeki tepe bellek okuması.
    sys.path.insert(0, str(ROOT / "scripts"))
    from benchmark_compression import peak_memory_mb

    idle = peak_memory_mb()
    times = []

    while len(times) <= WARM_RUNS and sum(times) < BUDGET_SECONDS * MILLISECONDS:
        started = time.perf_counter()
        detail = OPERATIONS[name](path)
        times.append((time.perf_counter() - started) * MILLISECONDS)

    return {
        "cold": times[0],
        "warm": statistics.median(times[1:]) if times[1:] else None,
        "idle_mb": idle,
        "peak_mb": peak_memory_mb(),
        "detail": detail,
    }


def _in_new_process(name: str, path: Path) -> dict:
    output = subprocess.run(
        [sys.executable, __file__, "--measure", name, str(path)],
        check=True,
        capture_output=True,
        encoding="utf-8",
    ).stdout

    return json.loads(output.splitlines()[-1])


def _measured(name: str, path: Path) -> dict:
    runs = [_in_new_process(name, path)]

    while len(runs) < COLD_RUNS and runs[0]["cold"] < (
        BUDGET_SECONDS * MILLISECONDS
    ):
        runs.append(_in_new_process(name, path))

    warm = [run["warm"] for run in runs if run["warm"] is not None]

    return {
        "işlem": name,
        "soğuk ms": round(statistics.median(run["cold"] for run in runs), 1),
        "sıcak ms": round(statistics.median(warm), 1) if warm else None,
        "boşta MB": runs[0]["idle_mb"],
        "tepe MB": max(run["peak_mb"] for run in runs),
        "ayrıntı": runs[0]["detail"],
    }


def main(documents: list[str]) -> None:
    EVIDENCE.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        for document in documents or map(str, PAGE_COUNTS):
            path = Path(document)

            if document.isdigit():
                path = fixtures.build(
                    Path(folder) / f"sentetik-{document}-sayfa.pdf",
                    fixtures.many_pages_document(int(document)),
                )

            print(f"\n{path.name}, {path.stat().st_size / 1024:.0f} KB")
            rows = []

            for name in OPERATIONS:
                rows.append(_measured(name, path))
                print("  ", *rows[-1].values(), sep=" | ", flush=True)

            _write(path, rows)


def _write(path: Path, rows: list[dict]) -> None:
    (EVIDENCE / f"{path.stem}.json").write_text(
        json.dumps(
            {
                "işletim sistemi": platform.platform(),
                "işlemci": platform.processor(),
                "python": platform.python_version(),
                "pikepdf": pikepdf.__version__,
                "belge": path.name,
                "bayt": path.stat().st_size,
                "sonuçlar": rows,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    if sys.argv[1:2] == ["--measure"]:
        print(json.dumps(measure(sys.argv[2], Path(sys.argv[3]))))
    else:
        main(sys.argv[1:])
