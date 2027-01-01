"""V2-10: görsel işlemlerinin süreleri, tepe belleği, iptal gecikmesi ve kaynak
büyümesi.

    PYTHONPATH=src python research/v2_10/image_benchmark.py [sonuc.json]

Her ölçüm yeni bir süreçtir; tablo turların ortancasıdır (ms)."""

import json
import statistics
import subprocess
import sys
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(_ROOT / "research" / folder) for folder in ("v2_08", "v2_00")
] + [str(_ROOT / "scripts")]

import numpy as np
import pikepdf
from benchmark import _MILLISECONDS, _Watch, peak_memory_mb
from PIL import Image

from pdf_reme.application.editing.image_layout import (
    FitMode,
    centered,
    moved,
    replaced,
    with_size,
)
from pdf_reme.application.editing.images import (
    ImageChange,
    ImageSelection,
    NewImage,
)
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.domain.document.geometry import Point
from pdf_reme.infrastructure.pdf.editing.pdf_document_editor import (
    PdfDocumentEditor,
)

_RUNS = 3
_PAGE = 595, 842
_REPEATS = 20
_MANY = 200
_KIB = 1024


def _picture(size: tuple[int, int], *, alpha: bool = False) -> Image.Image:
    """Fotoğraf gibi: yumuşak geçişler ve gürültü; kolay sıkışmaz."""
    random = np.random.default_rng(10)
    small = random.integers(0, 256, (24, 24, 3), dtype=np.uint8)
    smooth = np.asarray(
        Image.fromarray(small).resize(size, Image.Resampling.BICUBIC)
    ).astype(np.int16)
    noise = random.integers(-12, 13, smooth.shape)
    image = Image.fromarray(np.clip(smooth + noise, 0, 255).astype(np.uint8))

    if alpha:
        ramp = np.linspace(0, 255, size[0], dtype=np.uint8)
        image.putalpha(Image.fromarray(np.tile(ramp, (size[1], 1))))

    return image


def _encoded(image: Image.Image, kind: str) -> bytes:
    buffer = BytesIO()
    image.save(buffer, kind, **({"quality": 92} if kind == "JPEG" else {}))

    return buffer.getvalue()


def _document(path: Path, pages: int, images: int) -> Path:
    """Her sayfada aynı paylaşılan logo, metin ve `images` ayrı yerleşim."""
    picture = _picture((600, 400))

    with pikepdf.new() as pdf:
        logo = pdf.make_stream(
            _encoded(picture, "JPEG"),
            Type=pikepdf.Name.XObject,
            Subtype=pikepdf.Name.Image,
            Width=picture.width,
            Height=picture.height,
            ColorSpace=pikepdf.Name.DeviceRGB,
            BitsPerComponent=8,
            Filter=pikepdf.Name.DCTDecode,
        )
        font = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name.Font,
                Subtype=pikepdf.Name.Type1,
                BaseFont=pikepdf.Name.Helvetica,
                Encoding=pikepdf.Name.WinAnsiEncoding,
            )
        )
        columns = 10 if images > 1 else 1
        width, height = (50, 33) if images > 1 else (240, 160)

        for number in range(pages):
            page = pdf.add_blank_page(page_size=_PAGE)
            page.Resources = pikepdf.Dictionary(
                XObject=pikepdf.Dictionary(Logo=logo),
                Font=pikepdf.Dictionary(F1=font),
            )
            text = "".join(
                f"BT /F1 10 Tf 30 {y} Td (Page {number + 1} line {y}) Tj ET\n"
                for y in range(780, 830, 12)
            )
            draws = "".join(
                f"q {width} 0 0 {height} {30 + i % columns * 54} "
                f"{720 - height - i // columns * 35} cm /Logo Do Q\n"
                for i in range(images)
            )
            page.Contents = pdf.make_stream((text + draws).encode())

        pdf.save(path)

    return path


def _measure(path: Path, picture: bytes) -> dict[str, float]:
    watch = _Watch()
    check = {"check_cancelled": watch.check_cancelled}
    editor = watch.measure("aç", PdfDocumentEditor.open, path)

    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        session = EditingSession(editor)
        page = session.order[len(session.order) // 2]

        def selection(index: int = 0) -> ImageSelection:
            return ImageSelection(session.page(page).content.page, index)

        def place(index: int = 0):
            return session.page(page).images[index].placement

        watch.measure("ilk analiz", session.page, page, **check)
        watch.measure("seç", session.describe_image, selection(), **check)
        shift = ImageChange(moved(place(), 12, -30))
        watch.measure(
            "taşı, önizle",
            session.preview_image,
            selection(),
            shift,
            allows_covering=True,
            **check,
        )
        watch.measure(
            "taşı, uygula",
            session.change_image,
            selection(),
            shift,
            allows_covering=True,
            **check,
        )
        width, height = 200.0, 133.0
        watch.measure(
            "boyutlandır",
            session.change_image,
            selection(),
            ImageChange(with_size(place(), width, height)),
            allows_covering=True,
            **check,
        )
        image: NewImage = watch.measure(
            "görseli yükle", session.load_image, picture
        )
        size = 180.0, 180.0 * image.height / image.width
        watch.measure(
            "görsel ekle",
            session.insert_image,
            page,
            image,
            centered(size, Point(400, 130)),
            allows_covering=True,
            **check,
        )

        def replace_once() -> None:
            old = place()
            session.change_image(
                selection(),
                ImageChange(
                    replaced(old, (image.width, image.height), FitMode.FIT),
                    image,
                ),
                allows_covering=True,
                **check,
            )

        watch.measure("değiştir", replace_once)
        once = Path(folder) / "once.pdf"
        watch.measure("kaydet ve doğrula", session.save_as, once, **check)

        def repeat(action: Callable[[], object]) -> None:
            for _ in range(_REPEATS):
                action()

        watch.measure(f"{_REPEATS} kez değiştir", repeat, replace_once)
        many = Path(folder) / "many.pdf"
        session.save_as(many, **check)
        watch.measure(f"{_REPEATS} geri al", repeat, session.undo)
        watch.measure(f"{_REPEATS} yinele", repeat, session.redo)
        watch.measure("oturumu kapat", session.close)
        growth = (many.stat().st_size - once.stat().st_size) / _KIB

    # Açık kalan bir dosya tutamacı Windows'ta silmeyi engeller.
    path.unlink()

    return watch.stages | {
        "iptal gecikmesi": watch.longest_gap * _MILLISECONDS,
        f"{_REPEATS} değişiklikte büyüme KB": growth,
        "tepe MB": peak_memory_mb(),
    }


_SCENARIOS = {
    "tek görsel": (1, 1, "JPEG", (1200, 800)),
    f"{_MANY} görselli sayfa": (1, _MANY, "JPEG", (1200, 800)),
    "100 sayfa, paylaşılan logo": (100, 1, "JPEG", (1200, 800)),
    "1.000 sayfa": (1000, 1, "JPEG", (1200, 800)),
    "saydam PNG, 4 MP": (1, 1, "PNG", (2400, 1700)),
    "JPEG, 24 MP": (1, 1, "JPEG", (6000, 4000)),
}


def _run(name: str) -> dict[str, float]:
    pages, images, kind, size = _SCENARIOS[name]

    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        path = _document(Path(folder) / "kaynak.pdf", pages, images)
        picture = Path(folder) / "gorsel"
        picture.write_bytes(
            _encoded(_picture(size, alpha=kind == "PNG"), kind)
        )
        output = subprocess.run(
            [sys.executable, __file__, "--measure", str(path), str(picture)],
            check=True,
            capture_output=True,
            encoding="utf-8",
        ).stdout

    return json.loads(output.splitlines()[-1])


def main(target: Path | None) -> None:
    results = {}

    for name in _SCENARIOS:
        runs = [_run(name) for _ in range(_RUNS)]
        results[name] = {
            stage: round(statistics.median(run[stage] for run in runs), 1)
            for stage in runs[0]
        }
        print(f"\n{name}")
        for stage, value in results[name].items():
            print(f"  {stage:<32}{value:>10}")

    if target:
        target.write_text(
            json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8"
        )


if __name__ == "__main__":
    if sys.argv[1:2] == ["--measure"]:
        source, new = map(Path, sys.argv[2:])
        print(json.dumps(_measure(source, new.read_bytes())))
    else:
        main(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
