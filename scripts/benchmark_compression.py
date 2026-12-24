"""Sıkıştırma hattını veri setindeki belgelerde ölçer.

Her koşu ayrı bir süreçte yapılır; böylece tepe bellek belge başına
ölçülür ve takılan bir belge diğerlerini engellemez. Seviyeler hazır
profiller, bir özel ayar ve Dengeli ayarla hedef boyut aramasıdır.
"""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_ROOT / "src"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

ENGINE = "pipeline"
PROFILE_LEVELS = ("light", "balanced", "strong", "custom")
# Hedef boyutun kaynak boyuta oranı; None hiçbir belgede erişilemez.
TARGET_LEVELS = {
    "target75": 0.75,
    "target50": 0.5,
    "target_unreachable": None,
}
LEVELS = (*PROFILE_LEVELS, *TARGET_LEVELS)
UNREACHABLE_TARGET_BYTES = 1024
CUSTOM_MIN_DPI = 72
CUSTOM_MAX_DPI = 110
CUSTOM_QUALITY = 60
SAMPLE_IMAGES = 5
RUN_TIMEOUT_SECONDS = 600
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


def level_options(level: str, original_size: int, allow_raster: bool):
    from pdf_reme.application.compression.options import (
        CompressionProfile,
        PdfCompressionOptions,
    )
    from pdf_reme.application.compression.presets import get_preset_options

    target = None

    if level == "custom":
        options = PdfCompressionOptions(
            CompressionProfile.CUSTOM,
            CUSTOM_MIN_DPI,
            CUSTOM_MAX_DPI,
            CUSTOM_QUALITY,
        )
    elif level in TARGET_LEVELS:
        options = get_preset_options(CompressionProfile.BALANCED)
        ratio = TARGET_LEVELS[level]
        target = (
            UNREACHABLE_TARGET_BYTES
            if ratio is None
            else round(original_size * ratio)
        )
    else:
        options = get_preset_options(CompressionProfile(level))

    return replace(
        options,
        target_size_bytes=target,
        allow_raster_fallback=allow_raster,
    )


def compress(
    source: Path,
    output: Path,
    level: str,
    allow_raster: bool,
) -> dict:
    from pdf_reme.infrastructure.pdf.pdf_compression_pipeline import (
        PdfCompressionPipeline,
    )

    pipeline = PdfCompressionPipeline()
    options = level_options(level, source.stat().st_size, allow_raster)
    started = time.perf_counter()
    outcome = pipeline.compress(source, output, options)
    record = {
        "original_bytes": outcome.original_size_bytes,
        "output_bytes": outcome.output_size_bytes,
        "used_original": outcome.original_preserved,
        "preserved_reason": (
            outcome.original_preserved_reason.value
            if outcome.original_preserved_reason
            else None
        ),
        "attempts": outcome.attempt_count,
        "rasterized": outcome.rasterized,
        "seconds": round(time.perf_counter() - started, 2),
        "peak_mb": peak_memory_mb(),
    }

    if options.target_size_bytes is None:
        # Tahmin, süre ve bellek ölçüldükten sonra hesaplanır.
        estimate = pipeline.forecast(
            pipeline.analyze(source),
            options,
        ).estimate
        record["estimated_min_bytes"] = estimate.estimated_min_size_bytes
        record["estimated_max_bytes"] = estimate.estimated_max_size_bytes
    else:
        record["target_bytes"] = options.target_size_bytes
        record["target_reached"] = outcome.target_reached
        record["floor_reached"] = outcome.floor_reached

    return record


def run_single(
    source: Path,
    level: str,
    allow_raster: bool,
    quality: bool,
    samples: Path | None,
) -> dict:
    record = {
        "document": source.stem,
        "engine": ENGINE,
        "level": level,
        "allow_raster": allow_raster,
    }
    hash_before = sha256(source)

    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "output" / "output.pdf"
        # Hattın geçici klasörleri burada açılır; koşu sonunda boş kalmalı.
        temp = Path(directory) / "temp"
        temp.mkdir()
        previous, tempfile.tempdir = tempfile.tempdir, str(temp)

        try:
            record.update(compress(source, output, level, allow_raster))
            record["status"] = "ok"
            record["temp_leftovers"] = len(list(temp.iterdir())) + sum(
                path != output for path in output.parent.iterdir()
            )

            if quality and not record["used_original"]:
                record.update(
                    measure_quality(
                        source,
                        output,
                        record,
                        samples,
                    )
                )
        except Exception as error:  # noqa: BLE001 - her hata ölçüm sonucudur
            record["status"] = f"error:{type(error).__name__}"
        finally:
            tempfile.tempdir = previous

    record["source_intact"] = sha256(source) == hash_before
    return record


def measure_quality(
    source: Path,
    output: Path,
    record: dict,
    samples: Path | None,
) -> dict:
    from benchmark_quality import measure_images, measure_pages

    from pdf_reme.application.compression.errors import CompressionError

    result = {}

    # Görüntüye çevrilmiş çıktıda görsel eşleşmesi yoktur.
    if not record["rasterized"]:
        sample = (
            None
            if samples is None
            else samples / f"{source.stem}--{record['level']}.png"
        )
        result["images"] = measure_images(source, output, sample)

    try:
        result["pages"] = measure_pages(source, output)
    except CompressionError as error:
        # Çizilemeyecek kadar büyük sayfa da bir sonuçtur.
        result["pages"] = {"error": type(error).__name__}

    return result


def run_in_subprocess(source: Path, level: str, arguments) -> dict:
    command = [
        sys.executable,
        "-X",
        "utf8",
        __file__,
        str(source),
        "--levels",
        level,
        "--single",
    ]

    if arguments.allow_raster:
        command.append("--allow-raster")

    if arguments.quality:
        command.append("--quality")

    if arguments.samples is not None:
        command += ["--samples", str(arguments.samples)]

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
        "engine": ENGINE,
        "level": level,
        "status": status,
    }


def worst_images(records: list[dict], count: int) -> list[dict]:
    """95. yüzdeliği en yüksek görseller; her görsel bir kez."""
    rows = sorted(
        (
            {"document": record["document"], "level": record["level"], **row}
            for record in records
            for row in record.get("images", {}).get("worst", ())
        ),
        key=lambda row: row["p95_delta_e"],
        reverse=True,
    )
    unique = {}

    for row in rows:
        unique.setdefault((row["document"], row["page"], row["name"]), row)

    return list(unique.values())[:count]


def keep_worst_samples(records: list[dict], samples: Path) -> None:
    """Her koşunun örneğinden yalnızca en kötü birkaçı bırakılır."""
    chosen = {}

    for row in worst_images(records, len(records) * 10):
        path = samples / f"{row['document']}--{row['level']}.png"

        # Koşunun örneği, o koşunun en kötü görselidir.
        if path.exists() and path not in chosen:
            chosen[path] = row

        if len(chosen) == SAMPLE_IMAGES:
            break

    for record in records:
        path = samples / f"{record['document']}--{record['level']}.png"

        if path.exists() and path not in chosen:
            path.unlink()

    for number, (path, row) in enumerate(chosen.items(), start=1):
        path.replace(samples / f"worst-{number}--{path.name}")


def print_estimate_accuracy(rows: list[dict]) -> None:
    estimated = [row for row in rows if "estimated_min_bytes" in row]

    if not estimated:
        return

    hits = sum(
        row["estimated_min_bytes"]
        <= row["output_bytes"]
        <= row["estimated_max_bytes"]
        for row in estimated
    )
    print(
        f"{'':9} tahmin aralığında={hits}/{len(estimated)} "
        f"(%{hits / len(estimated) * 100:.1f})"
    )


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
            f"raster={sum(row['rasterized'] for row in rows)} "
            f"deneme={sum(row['attempts'] for row in rows)} "
            f"süre={sum(row['seconds'] for row in rows):.1f}s "
            f"tepe bellek={max(row['peak_mb'] or 0 for row in rows)} MB"
        )
        print_estimate_accuracy(rows)

        if level in TARGET_LEVELS:
            print(
                f"{'':9} hedefte="
                f"{sum(bool(row['target_reached']) for row in rows)}"
                f"/{len(rows)}"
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
    leftovers = sum(row.get("temp_leftovers", 0) for row in records)
    print(f"Geçici dosya artığı: {leftovers}")

    for row in worst_images(records, 10):
        print(
            f"görsel {row['document']} {row['level']} s.{row['page']} "
            f"{row['name']} ΔE ort={row['mean_delta_e']} "
            f"p95={row['p95_delta_e']}"
        )


def main() -> None:
    sys.stdout.reconfigure(errors="replace")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="PDF klasörü")
    parser.add_argument(
        "--allow-raster",
        action="store_true",
        help="Kazanç yoksa sayfaları görüntüye çevirmeye izin ver",
    )
    parser.add_argument(
        "--levels",
        nargs="+",
        choices=LEVELS,
        default=LEVELS,
    )
    parser.add_argument("--json", type=Path, help="Sonuç dosyası")
    parser.add_argument(
        "--quality",
        action="store_true",
        help="Görsel ve sayfa renk farkını da ölç",
    )
    parser.add_argument(
        "--samples",
        type=Path,
        help="En kötü görsellerin yan yana PNG klasörü (--quality ile)",
    )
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
                    arguments.levels[0],
                    arguments.allow_raster,
                    arguments.quality,
                    arguments.samples,
                )
            )
        )
        return

    if arguments.samples is not None:
        arguments.samples.mkdir(parents=True, exist_ok=True)

    jobs = [
        (source, level, arguments)
        for source in sorted(arguments.source.glob("*.pdf"))
        for level in arguments.levels
    ]

    with ThreadPoolExecutor(arguments.workers) as executor:
        records = list(
            executor.map(lambda job: run_in_subprocess(*job), jobs)
        )

    if arguments.samples is not None:
        keep_worst_samples(records, arguments.samples)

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
