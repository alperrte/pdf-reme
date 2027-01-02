"""Sürümlerin açılış süresini dönüşümlü ölçer (yalnızca Windows).

Hedef, kaynak kod klasörü ya da paketlenmiş programdır. Her açılış boş ve
geçici bir profille yapılır. `PDF_REME_LOCAL_DATA_DIR` değişkenini tanımayan
eski sürümler, ayarlarını gerçek kayıt defterine yazmamaları için önce
yamalanmalıdır.

    python research/v2_17/startup_benchmark.py TUR ad=hedef [ad=hedef …]
"""

import statistics
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from benchmark_startup import measure

_IDLE_SECONDS = 1.0


def _command(target: Path) -> list[str]:
    if target.suffix == ".exe":
        return [str(target)]

    return [sys.executable, str(target / "start_app.py")]


def main() -> None:
    rounds = int(sys.argv[1])
    targets = {
        name: Path(path).resolve()
        for name, path in (value.split("=", 1) for value in sys.argv[2:])
    }
    results = {name: [] for name in targets}

    for number in range(rounds + 1):
        for name, target in targets.items():
            with TemporaryDirectory(ignore_cleanup_errors=True) as home:
                result = measure(_command(target), Path(home), _IDLE_SECONDS)

            # İlk tur yalnızca dosyaları disk önbelleğine alır.
            if number:
                results[name].append(result)

    for name, values in results.items():
        times, private, _ = zip(*values, strict=True)
        ordered = sorted(times)
        p95 = statistics.quantiles(ordered, n=20, method="inclusive")[-1]
        print(
            f"{name}: ortanca {statistics.median(ordered):.2f} sn, "
            f"p95 {p95:.2f} sn, en az {ordered[0]:.2f} sn, "
            f"özel bellek {statistics.median(private):.0f} MiB"
        )


if __name__ == "__main__":
    main()
