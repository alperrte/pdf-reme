"""PDF işlemleri sürerken arayüzün ne kadar beklediğini ölçer.

    python scripts/benchmark_ui.py CIKTI_KLASORU [--source KLASOR]

Her araç, uygulamadaki gibi ayrı bir iş parçacığında 400 sayfalık sentetik
taramayı işler. Bu sırada ana iş parçacığındaki 5 ms'lik zamanlayıcının en
uzun gecikmesi, arayüzün takılma süresidir. `--source`, karşılaştırılacak
başka bir sürümün `src` klasörüdür.
"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
SRC_DIR = SCRIPTS_DIR.parent / "src"
SCAN_PAGES = 400
SCAN_DPI = 200
TICK_MS = 5
RUN_TIMEOUT_SECONDS = 900
VISIBLE_STALL_MS = 100
BYTES_PER_MB = 1024 * 1024


def build_scan(path: Path) -> None:
    """Sayfalarının verisi birbirinden farklı, büyük bir tarama."""
    sys.path[:0] = [str(SCRIPTS_DIR), str(SRC_DIR)]
    from benchmark_enhancement import draw_page
    from PIL import ImageDraw

    clean, _ = draw_page(with_graphics=True)
    pages = []

    for number in range(1, SCAN_PAGES + 1):
        page = clean.copy()
        ImageDraw.Draw(page).text((40, 40), str(number), "black")
        pages.append(page)

    pages[0].save(
        path, save_all=True, append_images=pages[1:], resolution=SCAN_DPI
    )


def _compress(level: str):
    def run(source: Path, output: Path) -> None:
        from benchmark_compression import level_options

        from pdf_reme.infrastructure.pdf.pdf_compression_pipeline import (
            PdfCompressionPipeline,
        )

        PdfCompressionPipeline().compress(
            source, output, level_options(level, 0, allow_raster=False)
        )

    return run


def _enhance(source: Path, output: Path) -> None:
    from pdf_reme.application.enhancement.options import (
        ScanEnhancementOptions,
    )
    from pdf_reme.infrastructure.pdf.enhancement.pipeline import (
        PdfEnhancementPipeline,
    )

    PdfEnhancementPipeline().enhance(source, output, ScanEnhancementOptions())


def _bates(source: Path, output: Path) -> None:
    from pdf_reme.application.bates.options import BatesFormat, BatesOptions
    from pdf_reme.application.bates.plan import plan_numbers
    from pdf_reme.infrastructure.pdf.bates.pipeline import PdfBatesPipeline

    options = BatesOptions(format=BatesFormat(prefix="A-"))
    PdfBatesPipeline().number(
        source, output, plan_numbers([SCAN_PAGES], options)[0], options
    )


TOOLS = {
    "compress-light": _compress("light"),
    "compress-balanced": _compress("balanced"),
    "compress-strong": _compress("strong"),
    "enhance": _enhance,
    "bates": _bates,
}


def measure(tool: str, source: Path, folder: Path) -> dict:
    from benchmark_compression import peak_memory_mb
    from PySide6.QtCore import QThread, QTimer
    from PySide6.QtGui import QGuiApplication

    application = QGuiApplication([])
    output = folder / f"{tool}.pdf"
    output.unlink(missing_ok=True)

    class Work(QThread):
        error = None

        def run(self) -> None:
            try:
                TOOLS[tool](source, output)
            except Exception as error:
                self.error = repr(error)
                raise

    delays = []
    last = time.perf_counter()

    def tick() -> None:
        nonlocal last
        now = time.perf_counter()
        delays.append((now - last) * 1000 - TICK_MS)
        last = now

    timer = QTimer(interval=TICK_MS)
    timer.timeout.connect(tick)
    work = Work()
    work.finished.connect(application.quit)
    timer.start()
    started = time.perf_counter()
    work.start()
    application.exec()
    seconds = time.perf_counter() - started
    work.wait()

    import pdf_reme

    return {
        "tool": tool,
        "source": str(Path(pdf_reme.__file__).parents[1]),
        "seconds": round(seconds, 1),
        "longest_stall_ms": round(max(delays)),
        "visible_stalls": sum(d > VISIBLE_STALL_MS for d in delays),
        "peak_mb": round(peak_memory_mb() or 0),
        "output_mb": round(output.stat().st_size / BYTES_PER_MB, 1)
        if output.exists()
        else None,
        "error": work.error,
    }


def _run(tool: str, source: Path, arguments) -> dict:
    run = subprocess.run(
        [
            sys.executable,
            __file__,
            str(arguments.folder),
            "--source",
            str(arguments.source),
            "--one",
            tool,
            "--document",
            str(source),
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=RUN_TIMEOUT_SECONDS,
        check=False,
    )

    if run.returncode:
        return {"tool": tool, "error": run.stderr.strip()[-300:]}

    return json.loads(run.stdout.strip().splitlines()[-1])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--source", type=Path, default=SRC_DIR)
    parser.add_argument("--document", type=Path)
    parser.add_argument("--tools", nargs="+", default=list(TOOLS))
    parser.add_argument("--one", help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    arguments.folder.mkdir(parents=True, exist_ok=True)

    if arguments.one:
        # SRC_DIR baştan listede olmazsa diğer betikler onu öne ekler ve
        # karşılaştırılacak sürüm yerine bu kod ölçülür.
        sys.path[:0] = [
            str(arguments.source.resolve()),
            str(SCRIPTS_DIR),
            str(SRC_DIR),
        ]
        print(
            json.dumps(
                measure(
                    arguments.one, arguments.document, arguments.folder
                )
            )
        )
        return

    source = arguments.document or arguments.folder / "scan-0400.pdf"

    if not source.exists():
        build_scan(source)

    # Süreler birbirini etkilemesin diye araçlar sırayla çalışır.
    rows = [_run(tool, source, arguments) for tool in arguments.tools]
    (arguments.folder / "results.json").write_text(
        json.dumps(rows, indent=1), "utf-8"
    )

    for row in rows:
        print(json.dumps(row))


if __name__ == "__main__":
    main()
