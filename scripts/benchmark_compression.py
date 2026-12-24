"""Sıkıştırma motorunu veri setindeki belgelerde ölçer.

Her koşu ayrı bir süreçte yapılır; böylece tepe bellek belge başına
ölçülür ve takılan bir belge diğerlerini engellemez.
"""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

LEVELS = ("light", "balanced", "strong")
RUN_TIMEOUT_SECONDS = 300
DEFAULT_WORKERS = 4
BYTES_PER_MB = 1024 * 1024


def peak_memory_mb() -> float | None:
    """Bu sürecin tepe belleği; ölçülemeyen platformda None."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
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

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        query = kernel32.K32GetProcessMemoryInfo
        query.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(Counters),
            wintypes.DWORD,
        )

        if not query(
            kernel32.GetCurrentProcess(),
            ctypes.byref(counters),
            counters.cb,
        ):
            return None

        return round(counters.PeakWorkingSetSize / BYTES_PER_MB, 1)

    return None


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compress_legacy(source: Path, output: Path, level: str) -> dict:
    from pdf_reme.infrastructure.pdf.pdf_compression_service import (
        PdfCompressionService,
    )

    result = PdfCompressionService().compress(source, output, level)

    return {
        "original_bytes": result.original_size,
        "output_bytes": result.compressed_size,
        "used_original": result.used_original_fallback,
    }


ENGINES = {"legacy": compress_legacy}


def run_single(source: Path, engine: str, level: str) -> dict:
    record = {
        "document": source.stem,
        "engine": engine,
        "level": level,
    }
    hash_before = sha256(source)
    started = time.perf_counter()

    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "output.pdf"

        try:
            record.update(ENGINES[engine](source, output, level))
            record["status"] = "ok"
        except Exception as error:  # noqa: BLE001 - her hata ölçüm sonucudur
            record["status"] = f"error:{type(error).__name__}"

        record["seconds"] = round(time.perf_counter() - started, 2)
        record["peak_mb"] = peak_memory_mb()

    record["source_intact"] = sha256(source) == hash_before
    return record


def run_in_subprocess(source: Path, engine: str, level: str) -> dict:
    command = [
        sys.executable,
        "-X",
        "utf8",
        __file__,
        str(source),
        "--engine",
        engine,
        "--levels",
        level,
        "--single",
    ]

    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            check=False,
            encoding="utf-8",
            timeout=RUN_TIMEOUT_SECONDS,
        )
        return json.loads(completed.stdout.splitlines()[-1])
    except subprocess.TimeoutExpired:
        status = "timeout"
    except (IndexError, json.JSONDecodeError):
        status = "crash"

    return {
        "document": source.stem,
        "engine": engine,
        "level": level,
        "status": status,
    }


def print_summary(records: list[dict]) -> None:
    for level in LEVELS:
        rows = [
            row
            for row in records
            if row["level"] == level and row["status"] == "ok"
        ]

        if not rows:
            continue

        original = sum(row["original_bytes"] for row in rows)
        output = sum(row["output_bytes"] for row in rows)
        print(
            f"{level:9} belge={len(rows)} "
            f"küçülme=%{(1 - output / original) * 100:.1f} "
            f"orijinal={sum(row['used_original'] for row in rows)} "
            f"süre={sum(row['seconds'] for row in rows):.1f}s "
            f"tepe bellek={max(row['peak_mb'] or 0 for row in rows)} MB"
        )

    failures = [row for row in records if row["status"] != "ok"]

    for row in failures:
        print(f"HATA {row['document']} {row['level']}: {row['status']}")

    damaged = [
        row["document"]
        for row in records
        if not row.get("source_intact", True)
    ]
    print(f"Kaynağı değişen belge: {damaged or 'yok'}")


def main() -> None:
    sys.stdout.reconfigure(errors="replace")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="PDF klasörü")
    parser.add_argument(
        "--engine",
        choices=tuple(ENGINES),
        default="legacy",
    )
    parser.add_argument(
        "--levels",
        nargs="+",
        choices=LEVELS,
        default=LEVELS,
    )
    parser.add_argument("--json", type=Path, help="Sonuç dosyası")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument(
        "--single",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    arguments = parser.parse_args()

    if arguments.single:
        print(
            json.dumps(
                run_single(
                    arguments.source,
                    arguments.engine,
                    arguments.levels[0],
                )
            )
        )
        return

    jobs = [
        (source, arguments.engine, level)
        for source in sorted(arguments.source.glob("*.pdf"))
        for level in arguments.levels
    ]

    with ThreadPoolExecutor(arguments.workers) as executor:
        records = list(
            executor.map(lambda job: run_in_subprocess(*job), jobs)
        )

    if arguments.json is not None:
        arguments.json.parent.mkdir(parents=True, exist_ok=True)
        arguments.json.write_text(
            json.dumps(records, indent=1, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    print_summary(records)


if __name__ == "__main__":
    main()
