"""Bates numaralandırmayı sentetik ve gerçek PDF'lerde ölçer.

    python scripts/benchmark_bates.py CIKTI_KLASORU [--documents KLASOR]

Her belge ayrı süreçte numaralanır. Numaralar çıktıdan PDFium ile geri
okunup beklenen değerle karşılaştırılır. Çıktı klasörüne `results.json` ve
gözle inceleme için her belgenin ilk ve son sayfası (`*.png`) yazılır.
"""

import argparse
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
SRC_DIR = SCRIPTS_DIR.parent / "src"

for folder in (SCRIPTS_DIR, SRC_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import pikepdf
from benchmark_compression import peak_memory_mb, sha256
from pikepdf import Dictionary, Name

A4 = 595, 842
SCAN_DPI = 200
SCAN_PAGES = 100
MIXED_PAGES = 100
TEXT_PAGE_COUNTS = 1, 10, 100, 500, 1000
BATCH = "batch"
BATCH_FILES = 20
BATCH_PAGES = 25
LINES_PER_PAGE = 45
RUN_TIMEOUT_SECONDS = 900
IMAGE_PIXELS = 1200
PREFIX = "ŞİRKET-"
# Karma belge: farklı boyut, yön ve kırpma.
MIXED_SIZES = A4, (842, 595), (1191, 842), (420, 595), (2384, 1684)
MIXED_ROTATIONS = 0, 90, 180, 270


def _text_page(pdf: pikepdf.Pdf, size: tuple[int, int], number: int):
    page = pdf.add_blank_page(page_size=size)
    lines = " ".join(
        f"({number}.{line} The quick brown fox jumps over the lazy dog) Tj T*"
        for line in range(LINES_PER_PAGE)
    )
    page.Resources = Dictionary(
        Font=Dictionary(
            F1=Dictionary(
                Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica
            )
        )
    )
    page.Contents = pdf.make_stream(
        f"BT /F1 9 Tf 12 TL 40 {size[1] - 50} Td {lines} ET".encode()
    )

    return page


def _build_text(path: Path, pages: int) -> None:
    with pikepdf.new() as pdf:
        for number in range(1, pages + 1):
            _text_page(pdf, A4, number)

        pdf.save(path)


def _build_mixed(path: Path) -> None:
    with pikepdf.new() as pdf:
        for index in range(MIXED_PAGES):
            width, height = MIXED_SIZES[index % len(MIXED_SIZES)]
            page = _text_page(pdf, (width, height), index + 1)
            page.Rotate = MIXED_ROTATIONS[index % len(MIXED_ROTATIONS)]

            if index % 3 == 0:
                page.CropBox = [20, 30, width - 25, height - 35]

        pdf.save(path)


def _build_scan(path: Path) -> None:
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


def build_documents(folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)

    for pages in TEXT_PAGE_COUNTS:
        _build_text(folder / f"text-{pages:04d}.pdf", pages)

    _build_mixed(folder / "mixed-0100.pdf")
    _build_scan(folder / "scan-0100.pdf")
    batch = folder / BATCH
    batch.mkdir(exist_ok=True)

    for index in range(BATCH_FILES):
        _build_text(batch / f"{index + 1:02d}.pdf", BATCH_PAGES)

    return [*sorted(folder.glob("*.pdf")), batch]


def _check_numbers(output: Path, expected: dict[int, str], image: Path) -> int:
    """Doğru okunan sayfa sayısı; ilk ve son sayfanın görüntüsünü yazar."""
    from pdf_reme.infrastructure.pdf.pdf_page_renderer import (
        open_document,
        render_page,
    )

    with open_document(output) as document:
        correct = sum(
            document.getAllText(page - 1).text().count(text) == 1
            for page, text in expected.items()
        )

        for page in {1, document.pageCount()}:
            size = document.pagePointSize(page - 1)
            scale = IMAGE_PIXELS / max(size.width(), size.height())
            render_page(
                document,
                page - 1,
                (round(size.width() * scale), round(size.height() * scale)),
            ).save(image.with_name(f"{image.name}-{page}.png"))

    return correct


def _cancel_seconds(
    source: Path, output: Path, numbers, options, delay: float
) -> dict:
    """`delay` saniye sonra iptal edilen koşunun durma süresi."""
    from pdf_reme.application.compression.cancellation import (
        CancellationToken,
        CompressionCancelled,
    )
    from pdf_reme.infrastructure.pdf.bates.pipeline import PdfBatesPipeline

    token = CancellationToken()
    cancelled_at = []

    def cancel() -> None:
        cancelled_at.append(time.perf_counter())
        token.cancel()

    timer = threading.Timer(delay, cancel)
    timer.start()

    try:
        PdfBatesPipeline().number(
            source, output, numbers, options, None, token
        )
    except CompressionCancelled:
        return {
            "cancel_seconds": round(time.perf_counter() - cancelled_at[0], 2),
            "cancel_left_output": output.exists(),
        }
    finally:
        timer.cancel()

    return {}


def measure(target: Path, folder: Path) -> dict:
    """Bir belge veya sırayla numaralanan bir belge klasörü."""
    from PySide6.QtGui import QGuiApplication

    from pdf_reme.application.bates.options import BatesFormat, BatesOptions
    from pdf_reme.application.bates.plan import plan_numbers
    from pdf_reme.application.bates.preview import BatesPreviewRequest
    from pdf_reme.infrastructure.pdf.bates.pipeline import PdfBatesPipeline
    from pdf_reme.infrastructure.pdf.bates.preview import PdfBatesPreview

    application = QGuiApplication([])
    sources = sorted(target.glob("*.pdf")) if target.is_dir() else [target]
    digests = [sha256(source) for source in sources]
    options = BatesOptions(format=BatesFormat(prefix=PREFIX))
    counts = []

    for source in sources:
        with pikepdf.open(source) as pdf:
            counts.append(len(pdf.pages))

    plan = plan_numbers(counts, options)
    outputs = [
        folder / f"{target.stem}-{index}.pdf" for index in range(len(sources))
    ]
    pipeline = PdfBatesPipeline()

    for output in outputs:
        output.unlink(missing_ok=True)

    started = time.perf_counter()
    results = [
        pipeline.number(source, output, numbers, options)
        for source, output, numbers in zip(sources, outputs, plan)
    ]
    seconds = time.perf_counter() - started
    pages = sum(counts)
    row = {
        "document": target.stem,
        "files": len(sources),
        "pages": pages,
        "seconds": round(seconds, 2),
        "ms_per_page": round(seconds / pages * 1000, 1),
        "peak_mb": round(peak_memory_mb() or 0),
        "size_before": sum(r.original_size_bytes for r in results),
        "size_after": sum(r.output_size_bytes for r in results),
        "first": results[0].first_text,
        "last": results[-1].last_text,
    }
    preview = PdfBatesPreview(sources[0])

    for key, number in (("preview_first", 1), ("preview_again", 2)):
        started = time.perf_counter()
        preview.render(
            1, BatesPreviewRequest(number, options.format, options.style)
        )
        row[key] = round(time.perf_counter() - started, 3)

    preview.close()

    if len(sources) == 1:
        cancelled = folder / "cancelled.pdf"
        cancelled.unlink(missing_ok=True)
        row |= _cancel_seconds(
            sources[0], cancelled, plan[0], options, seconds / 2
        )

    row["correct_pages"] = sum(
        _check_numbers(
            output,
            {page: options.format.text(n) for page, n in numbers.values.items()},
            output.with_suffix(""),
        )
        for output, numbers in zip(outputs, plan)
    )
    row["source_unchanged"] = [sha256(s) for s in sources] == digests
    del application

    return row


def _run(target: Path, folder: Path) -> dict:
    run = subprocess.run(
        [sys.executable, __file__, str(folder), "--one", str(target)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=RUN_TIMEOUT_SECONDS,
        check=False,
    )

    if run.returncode:
        return {
            "document": target.stem,
            "error": run.stderr.strip().splitlines()[-1][:200],
        }

    return json.loads(run.stdout.strip().splitlines()[-1])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--documents", type=Path)
    parser.add_argument("--one", type=Path, help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    folder = arguments.folder

    if arguments.one:
        print(json.dumps(measure(arguments.one, folder)))
        return

    targets = build_documents(folder / "documents")

    if arguments.documents:
        targets += sorted(arguments.documents.glob("*.pdf"))

    rows = [_run(target, folder) for target in targets]
    (folder / "results.json").write_text(json.dumps(rows, indent=1), "utf-8")

    for row in rows:
        print(json.dumps(row))


if __name__ == "__main__":
    main()
