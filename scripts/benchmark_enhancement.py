"""Tarama iyileştirmeyi gerçek ve sentetik taramalarda ölçer.

Sentetik sayfaların metni, eğikliği ve bozulması bilindiğinden OCR
doğruluğu ve eğiklik hatası gerçek değere göre hesaplanır. OCR, Windows'un
çevrimdışı motorudur; bulunmadığı yerde sütun boş kalır.

    python scripts/benchmark_enhancement.py CIKTI_KLASORU [--scans KLASOR]

`--scans` klasöründeki PDF'ler de ölçülür; yanındaki `ad.txt`, belgenin
ilk sayfasının doğru metni sayılır. Çıktı klasörüne her koşunun öncesi ve
sonrası (`*.png`) ile `results.json` yazılır.
"""

import argparse
import difflib
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
SRC_DIR = SCRIPTS_DIR.parent / "src"

for folder in (SCRIPTS_DIR, SRC_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import cv2
import numpy as np
import pikepdf
from benchmark_compression import peak_memory_mb
from pikepdf import Dictionary, Name
from PIL import Image, ImageDraw, ImageFont

FONTS = SRC_DIR / "pdf_reme" / "resources" / "fonts"
DPI = 200
PAGE_POINTS = 595, 842
SKEW_ANGLE = 2.6
LARGE_PAGE_COUNT = 60
RUN_TIMEOUT_SECONDS = 600
PROFILES = ("auto", "text", "black_white", "faded", "color")
LARGE = "synthetic-large"
TITLE = "Belge Teslim Tutanağı"
BODY = (
    "Aşağıda dökümü yapılan evrak, arşiv yönetmeliğinin ilgili maddesi",
    "uyarınca sayılarak teslim alınmıştır. Eksik veya okunamayan sayfa",
    "bulunduğunda teslim eden birim yazılı olarak bilgilendirilir ve",
    "eksikler on iş günü içinde tamamlanır. Bu süre en fazla bir kez",
    "uzatılabilir. Tutanağın birinci nüshası arşivde, ikinci nüshası",
    "teslim eden birimde saklanır. Kayıt numarası 2041/173 olarak",
    "verilmiştir; sonraki yazışmalarda bu numara kullanılmalıdır.",
)
NOTES = (
    "Bu bölüm küçük yazının okunabilirliğini ölçmek için eklenmiştir.",
    "Ödeme planı 14 taksitten oluşur ve son taksit 30 Haziran günüdür.",
    "Gecikme durumunda günlük oran binde iki olarak uygulanır.",
)
ROWS = (
    ("Dosya", "Sayfa", "Tutar"),
    ("Personel", "128", "4.750,00"),
    ("Muhasebe", "364", "18.209,45"),
    ("Hukuk", "91", "7.030,60"),
)
OCR_SCRIPT = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($operation, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.Wait() | Out-Null
    $task.Result
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($args[0])) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$text = (Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])).Text
[IO.File]::WriteAllText($args[1], $text)
"""


def _font(points: float, name: str = "PlusJakartaSans-Regular.ttf"):
    return ImageFont.truetype(FONTS / name, round(points * DPI / 72))


def _px(points: float) -> int:
    return round(points * DPI / 72)


def draw_page(with_graphics: bool) -> tuple[Image.Image, str]:
    """Temiz sayfa ve üzerindeki metin."""
    page = Image.new("RGB", (_px(PAGE_POINTS[0]), _px(PAGE_POINTS[1])), "white")
    draw = ImageDraw.Draw(page)
    texts = [TITLE]
    draw.text((_px(60), _px(60)), TITLE, "#101010", _font(18))
    y = 105

    for line in BODY:
        draw.text((_px(60), _px(y)), line, "#141414", _font(11))
        texts.append(line)
        y += 18

    y += 14

    for row in ROWS:
        for column, cell in enumerate(row):
            left = 60 + column * 150
            draw.rectangle(
                (_px(left), _px(y), _px(left + 150), _px(y + 22)),
                outline="#303030",
                width=1,
            )
            draw.text((_px(left + 8), _px(y + 4)), cell, "#141414", _font(10))
            texts.append(cell)
        y += 22

    y += 20

    for line in NOTES:
        draw.text((_px(60), _px(y)), line, "#202020", _font(7.5))
        texts.append(line)
        y += 12

    if with_graphics:
        _draw_graphics(draw, y + 20)

    return page, " ".join(texts)


def _draw_graphics(draw: ImageDraw.ImageDraw, top: float) -> None:
    colors = ("#D9480F", "#2B8A3E", "#1864AB", "#F2C037", "#862E9C")

    for index, color in enumerate(colors):
        height = 60 + 25 * index
        left = 70 + index * 44
        draw.rectangle(
            (_px(left), _px(top + 180 - height), _px(left + 30), _px(top + 180)),
            fill=color,
        )

    # Geçişli bir fotoğraf alanı ve kırmızı mühür.
    for step in range(_px(180)):
        shade = 40 + round(170 * step / _px(180))
        draw.line(
            (_px(320) + step, _px(top), _px(320) + step, _px(top + 110)),
            fill=(shade, 90, 220 - shade // 2),
        )

    draw.ellipse(
        (_px(360), _px(top + 125), _px(450), _px(top + 215)),
        outline="#C92A2A",
        width=_px(2),
    )


def _skewed(pixels: np.ndarray, border: float = 255) -> np.ndarray:
    height, width = pixels.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), SKEW_ANGLE, 1)

    return cv2.warpAffine(
        pixels,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderValue=(border,) * 3,
    )


def _yellowed(pixels: np.ndarray) -> np.ndarray:
    height, width = pixels.shape[:2]
    stains = np.random.default_rng(5).normal(0, 1, (12, 9))
    stains = cv2.resize(stains, (width, height), interpolation=cv2.INTER_CUBIC)
    paper = np.array([226, 205, 160]) + stains[..., None] * 7

    return pixels / 255 * paper


def _faded(pixels: np.ndarray) -> np.ndarray:
    return 238 - (255 - pixels) * 0.27


def _noisy(pixels: np.ndarray) -> np.ndarray:
    random = np.random.default_rng(7)
    noisy = pixels * 0.93 + random.normal(0, 17, pixels.shape[:2])[..., None]
    noisy[random.random(pixels.shape[:2]) < 0.0012] = 30

    return noisy


def _shadowed(pixels: np.ndarray) -> np.ndarray:
    height, width = pixels.shape[:2]
    x = np.linspace(0, 1, width)[None, :]
    y = np.linspace(0, 1, height)[:, None]
    light = 1 - 0.55 * np.exp(-x * 7) - 0.28 * np.clip(x + y - 1.1, 0, 1)

    return pixels * light[..., None]


def _low_resolution(pixels: np.ndarray) -> np.ndarray:
    return cv2.resize(pixels, None, fx=0.45, fy=0.45, interpolation=cv2.INTER_AREA)


# ad: (grafikli mi, bozulma, JPEG kalitesi)
DAMAGES = {
    "clean": (False, lambda pixels: pixels * 0.97, 88),
    "skewed": (False, _skewed, 88),
    "faded": (False, _faded, 88),
    "yellowed": (False, _yellowed, 88),
    "noisy": (False, _noisy, 88),
    "shadowed": (False, _shadowed, 88),
    "low-resolution": (False, _low_resolution, 60),
    "color": (True, lambda pixels: pixels * 0.95, 88),
    "color-yellowed-skewed": (
        True,
        lambda pixels: _skewed(_yellowed(pixels), 40),
        88,
    ),
}


def _add_scan(pdf: pikepdf.Pdf, pixels: np.ndarray, quality: int, text: str):
    """Sayfaya taramayı ve üzerine görünmez OCR satırını koyar."""
    buffer = BytesIO()
    image = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8))
    image.save(buffer, "JPEG", quality=quality)
    stream = pdf.make_stream(
        buffer.getvalue(),
        Type=Name.XObject,
        Subtype=Name.Image,
        Width=image.width,
        Height=image.height,
        ColorSpace=Name.DeviceRGB,
        BitsPerComponent=8,
        Filter=Name.DCTDecode,
    )
    page = pdf.add_blank_page(page_size=PAGE_POINTS)
    font = Dictionary(
        Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica
    )
    page.Resources = Dictionary(
        XObject=Dictionary(Scan=stream), Font=Dictionary(F1=font)
    )
    width, height = PAGE_POINTS
    page.Contents = pdf.make_stream(
        f"q {width} 0 0 {height} 0 0 cm /Scan Do Q "
        f"BT 3 Tr /F1 11 Tf 60 {height - 116} Td ({text}) Tj ET".encode()
    )


def build_scans(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)

    for name, (with_graphics, damage, quality) in DAMAGES.items():
        page, text = draw_page(with_graphics)

        with pikepdf.new() as pdf:
            _add_scan(
                pdf, damage(np.asarray(page, float)), quality, "ocr layer"
            )
            pdf.save(folder / f"synthetic-{name}.pdf")

        (folder / f"synthetic-{name}.txt").write_text(text, "utf-8")

    page, _ = draw_page(False)
    pixels = np.asarray(page, float)

    with pikepdf.new() as pdf:
        for index in range(LARGE_PAGE_COUNT):
            damage = (_yellowed, _skewed, _shadowed)[index % 3]
            _add_scan(pdf, damage(pixels), 88, f"page {index + 1}")

        pdf.save(folder / f"{LARGE}.pdf")


def _application():
    from PySide6.QtGui import QGuiApplication

    return QGuiApplication.instance() or QGuiApplication([])


def _render(path: Path, size: tuple[int, int] | None = None) -> np.ndarray:
    from pdf_reme.infrastructure.pdf.enhancement.page_canvas import (
        render_page,
    )
    from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

    with open_document(path) as document:
        if size is None:
            points = document.pagePointSize(0)
            size = _px(points.width()), _px(points.height())

        return render_page(document, 0, size)


def _words(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text.replace("ı", "i").casefold())
    plain = "".join(c for c in folded if not unicodedata.combining(c))

    return re.findall(r"[a-z0-9]+", plain)


def ocr_accuracy(image: Path, expected: str) -> float | None:
    """Doğru okunan sözcüklerin, belgedeki sözcüklere oranı."""
    if sys.platform != "win32":
        return None

    with tempfile.TemporaryDirectory() as folder:
        script = Path(folder) / "ocr.ps1"
        output = Path(folder) / "text.txt"
        script.write_text(OCR_SCRIPT, "utf-8")
        run = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", str(script), str(image.resolve()), str(output)],
            capture_output=True,
            check=False,
        )

        if run.returncode or not output.exists():
            return None

        found = _words(output.read_text("utf-8"))

    wanted = _words(expected)
    blocks = difflib.SequenceMatcher(
        None, wanted, found, autojunk=False
    ).get_matching_blocks()

    return round(sum(block.size for block in blocks) / len(wanted), 3)


def _contrast(pixels: np.ndarray) -> int:
    """Kâğıt ile en koyu %1'nin parlaklık farkı; kenar bandı sayılmaz."""
    gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    height, width = gray.shape
    inner = gray[height // 12 : -height // 12, width // 12 : -width // 12]

    return round(float(np.median(inner) - np.percentile(inner, 1)))


def measure(source: Path, profile: str, folder: Path) -> dict:
    """Bir belge ve profil; ayrı süreçte çalışır."""
    from pdf_reme.application.compression.cancellation import (
        CancellationToken,
        CompressionCancelled,
    )
    from pdf_reme.application.enhancement.options import (
        EnhancementProfile,
        ScanEnhancementOptions,
    )
    from pdf_reme.application.enhancement.presets import PROFILE_ADJUSTMENTS
    from pdf_reme.infrastructure.pdf.enhancement.pipeline import (
        PdfEnhancementPipeline,
    )
    from pdf_reme.infrastructure.pdf.enhancement.preview import (
        PdfEnhancementPreview,
    )

    application = _application()
    chosen = EnhancementProfile(profile)
    options = ScanEnhancementOptions(
        profile=chosen, adjustments=PROFILE_ADJUSTMENTS.get(chosen)
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    output = folder / f"{source.stem}-{profile}.pdf"
    output.unlink(missing_ok=True)
    result = PdfEnhancementPipeline().enhance(source, output, options)
    first = result.pages[0]
    row = {
        "document": source.stem,
        "profile": profile,
        "pages": len(result.pages),
        "enhanced": sum(p.skip_reason is None for p in result.pages),
        "seconds": round(result.elapsed_seconds, 2),
        "seconds_per_page": round(
            result.elapsed_seconds / len(result.pages), 2
        ),
        "peak_mb": round(peak_memory_mb() or 0),
        "size_before": result.original_size_bytes,
        "size_after": result.output_size_bytes,
        "angle": round(first.angle, 2),
        "cropped": first.cropped,
    }
    preview = PdfEnhancementPreview(source)

    for key in ("preview_first", "preview_again"):
        started = time.perf_counter()
        preview.render(1, options)
        row[key] = round(time.perf_counter() - started, 2)

    preview.close()

    if source.stem == LARGE:
        token = CancellationToken()
        cancelled_at = []

        def cancel() -> None:
            cancelled_at.append(time.perf_counter())
            token.cancel()

        timer = threading.Timer(2, cancel)
        timer.start()

        try:
            PdfEnhancementPipeline().enhance(
                source, folder / "cancelled.pdf", options, None, token
            )
        except CompressionCancelled:
            row["cancel_seconds"] = round(
                time.perf_counter() - cancelled_at[0], 2
            )

        row["cancel_left_output"] = (folder / "cancelled.pdf").exists()

    text = source.with_suffix(".txt")
    before, after = _render(source), _render(output)

    for label, pixels, path in (
        ("before", before, folder / f"{source.stem}-before-{profile}.png"),
        ("after", after, folder / f"{source.stem}-{profile}.png"),
    ):
        Image.fromarray(pixels).save(path)
        row[f"contrast_{label}"] = _contrast(pixels)
        row[f"ocr_{label}"] = (
            ocr_accuracy(path, text.read_text("utf-8"))
            if text.exists()
            else None
        )

    row["source_unchanged"] = (
        hashlib.sha256(source.read_bytes()).hexdigest() == digest
    )
    del application

    return row


def _run(source: Path, profile: str, folder: Path) -> dict:
    run = subprocess.run(
        [sys.executable, __file__, str(folder), "--one", str(source), profile],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=RUN_TIMEOUT_SECONDS,
        check=False,
    )

    if run.returncode:
        return {
            "document": source.stem,
            "profile": profile,
            "error": run.stderr.strip().splitlines()[-1][:200],
        }

    return json.loads(run.stdout.strip().splitlines()[-1])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--scans", type=Path)
    parser.add_argument("--profiles", nargs="+", default=PROFILES)
    parser.add_argument("--only", nargs="+", help="Belge adları")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--one", nargs=2, help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    folder = arguments.folder

    if arguments.one:
        source, profile = arguments.one
        print(json.dumps(measure(Path(source), profile, folder)))
        return

    build_scans(folder / "scans")
    sources = sorted((folder / "scans").glob("*.pdf"))

    if arguments.scans:
        sources += sorted(arguments.scans.glob("*.pdf"))

    jobs = [
        (source, profile)
        for source in sources
        for profile in arguments.profiles
        if (source.stem != LARGE or profile == "auto")
        and (not arguments.only or source.stem in arguments.only)
    ]

    with ThreadPoolExecutor(arguments.workers) as pool:
        rows = list(pool.map(lambda job: _run(*job, folder), jobs))

    (folder / "results.json").write_text(json.dumps(rows, indent=1), "utf-8")

    for row in rows:
        print(json.dumps(row))


if __name__ == "__main__":
    main()
