import argparse
import hashlib
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(
    __file__
).resolve().parents[1]

SRC_DIR = PROJECT_ROOT / "src"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(
        0,
        str(SRC_DIR),
    )

import pikepdf

from pdf_reme.application.compression.options import (
    CompressionProfile,
)
from pdf_reme.application.compression.planner import (
    AdaptiveCompressionPlanner,
)
from pdf_reme.application.compression.presets import (
    get_preset_options,
)
from pdf_reme.infrastructure.pdf.output_publisher import (
    OutputPublisher,
)
from pdf_reme.infrastructure.pdf.pdf_analysis_service import (
    PdfAnalysisService,
)
from pdf_reme.infrastructure.pdf.pdf_compression_estimator import (
    PdfCompressionEstimator,
)
from pdf_reme.infrastructure.pdf.pdf_structure_compression_engine import (
    PdfStructureCompressionEngine,
)


def format_size(size: int) -> str:
    return (
        f"{size / 1024 / 1024:.2f} MB "
        f"({size} bayt)"
    )


def sha256(path: Path) -> str:
    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def count_syntax_problems(path: Path) -> int:
    with pikepdf.open(path) as pdf:
        return len(pdf.check_pdf_syntax())


def default_output_path(
    source: Path,
    profile: str,
) -> Path:
    stem = f"{source.stem}-structure-{profile}"
    output = source.with_name(f"{stem}.pdf")
    number = 2

    while output.exists():
        output = source.with_name(
            f"{stem}-{number}.pdf"
        )
        number += 1

    return output


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Yapı koruyan PDF sıkıştırma "
            "motorunun manuel testi."
        )
    )
    parser.add_argument(
        "source",
        type=Path,
        help="Kaynak PDF",
    )
    parser.add_argument(
        "--profile",
        choices=(
            CompressionProfile.LIGHT.value,
            CompressionProfile.BALANCED.value,
            CompressionProfile.STRONG.value,
        ),
        default=CompressionProfile.BALANCED.value,
        help="Sıkıştırma profili",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Çıktı PDF (var olan dosya ezilmez)",
    )

    return parser.parse_args()


def compress_and_report(
    source: Path,
    output: Path,
    profile: str,
) -> bool:
    print("=== PDF-REME YAPI KORUYAN SIKIŞTIRMA TESTİ ===")
    print(f"Kaynak: {source}")
    print(f"Çıktı: {output}")
    print(f"Profil: {profile}")

    started = time.perf_counter()

    analysis = PdfAnalysisService().analyze(source)
    options = get_preset_options(
        CompressionProfile(profile)
    )
    plan = AdaptiveCompressionPlanner().create_plan(
        analysis,
        options,
    )
    estimate = PdfCompressionEstimator().estimate(
        analysis,
        plan,
    )

    print()
    print(
        "Orijinal boyut: "
        f"{format_size(analysis.file_size_bytes)}"
    )
    print(f"Sayfa sayısı: {analysis.page_count}")
    print(f"Unique image sayısı: {analysis.image_count}")
    print(
        "Toplam image stream boyutu: "
        f"{format_size(analysis.total_image_stream_bytes)}"
    )
    print(f"Text page sayısı: {analysis.text_page_count}")
    print(f"Vector page sayısı: {analysis.vector_page_count}")
    print(
        "Tahmini çıktı boyutu: "
        f"{format_size(estimate.estimated_min_size_bytes)} - "
        f"{format_size(estimate.estimated_max_size_bytes)}"
    )
    print(f"Planlanan görsel: {plan.image_count}")
    print(f"Değiştirilecek görsel: {plan.changed_image_count}")
    print(f"Korunacak görsel: {plan.kept_image_count}")

    with tempfile.TemporaryDirectory() as directory:
        candidate = Path(directory) / "candidate.pdf"
        result = PdfStructureCompressionEngine().apply(
            source,
            candidate,
            plan,
        )
        OutputPublisher().publish(candidate, output)

    elapsed = time.perf_counter() - started

    gain = (
        (result.original_size_bytes - result.output_size_bytes)
        / result.original_size_bytes
        * 100
    )

    print()
    print(
        "Gerçek çıktı boyutu: "
        f"{format_size(result.output_size_bytes)}"
    )
    print(f"Gerçek sıkıştırma oranı: %{gain:.2f}")
    print(f"Changed: {result.changed_image_count}")
    print(f"Resized: {result.resized_image_count}")
    print(f"Skipped: {result.skipped_image_count}")
    print(f"Unsupported: {result.unsupported_image_count}")
    print(f"İşlem süresi: {elapsed:.2f} sn")

    if result.output_size_bytes > result.original_size_bytes:
        print(
            "UYARI: Çıktı kaynaktan büyük; "
            "original fallback henüz uygulanmıyor."
        )

    output_analysis = PdfAnalysisService().analyze(output)
    source_problems = count_syntax_problems(source)
    output_problems = count_syntax_problems(output)

    print()
    print("Çıktı açılabiliyor: EVET")
    print(
        "Sözdizimi sorunu (kaynak / çıktı): "
        f"{source_problems} / {output_problems}"
    )

    comparisons = (
        ("Sayfa", analysis.page_count, output_analysis.page_count),
        (
            "Text page",
            analysis.text_page_count,
            output_analysis.text_page_count,
        ),
        (
            "Vector page",
            analysis.vector_page_count,
            output_analysis.vector_page_count,
        ),
    )

    for label, before, after in comparisons:
        print(f"{label} sayısı (kaynak / çıktı): {before} / {after}")

    return output_problems <= source_problems and all(
        before == after
        for _label, before, after in comparisons
    )


def main() -> None:
    # Yönlendirilen konsol kod sayfasında olmayan
    # karakterler script'i düşürmesin.
    sys.stdout.reconfigure(errors="replace")

    arguments = parse_arguments()
    source = arguments.source
    output = arguments.output or default_output_path(
        source,
        arguments.profile,
    )

    source_hash = None
    passed = False

    try:
        if source.is_file():
            source_hash = sha256(source)

        passed = compress_and_report(
            source,
            output,
            arguments.profile,
        )
    except (
        OSError,
        ValueError,
        RuntimeError,
        pikepdf.PdfError,
    ) as error:
        print()
        print(f"HATA: {error}")

    if source_hash is not None:
        source_hash_after = sha256(source)
        intact = source_hash_after == source_hash
        passed = passed and intact

        print()
        print(f"Kaynak SHA256 (önce): {source_hash}")
        print(f"Kaynak SHA256 (sonra): {source_hash_after}")
        print(
            "Kaynak bütünlüğü: "
            f"{'KORUNDU' if intact else 'BOZULDU'}"
        )

    print()
    print(f"SONUÇ: {'PASS' if passed else 'FAIL'}")

    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
