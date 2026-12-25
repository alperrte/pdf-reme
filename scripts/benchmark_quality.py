"""Sıkıştırılmış çıktının kaynaktan renk farkı (CIE Lab, ΔE76)."""

from pathlib import Path

import pikepdf
from pikepdf import Name
from PIL import Image, ImageChops, ImageCms, ImageMath

PAGE_DPI = 50
# Uzun belgede sayfalar bu sayıyla eşit aralıklı örneklenir.
MAX_COMPARED_PAGES = 50
WORST_IMAGES = 10
_PERCENTILE = 0.95
# ΔE, 8 bit haritada dörtte bir adımla tutulur.
_SCALE = 4
_SAMPLE_SIDE = 900
_TO_LAB = ImageCms.buildTransform(
    ImageCms.createProfile("sRGB"),
    ImageCms.createProfile("LAB"),
    "RGB",
    "LAB",
)


def delta_e(
    source: Image.Image,
    output: Image.Image,
) -> tuple[float, float]:
    """(ortalama, 95. yüzdelik) ΔE76; görseller aynı boyutta olmalı."""
    channels = [
        ImageChops.difference(first, second).convert("F")
        for first, second in zip(
            ImageCms.applyTransform(source.convert("RGB"), _TO_LAB).split(),
            ImageCms.applyTransform(output.convert("RGB"), _TO_LAB).split(),
        )
    ]
    # Pillow L kanalını 0-100 yerine 0-255 aralığında tutar.
    distance = ImageMath.lambda_eval(
        lambda image: (
            (image["light"] * (100 / 255)) ** 2
            + image["a"] ** 2
            + image["b"] ** 2
        )
        ** 0.5
        * _SCALE
        + 0.5,
        **dict(zip(("light", "a", "b"), channels)),
    )
    histogram = distance.convert("L").histogram()
    total = sum(histogram)
    mean = sum(value * count for value, count in enumerate(histogram)) / total
    seen = 0

    for value, count in enumerate(histogram):
        seen += count

        if seen >= total * _PERCENTILE:
            break

    return round(mean / _SCALE, 2), round(value / _SCALE, 2)


def measure_images(
    source: Path,
    output: Path,
    sample: Path | None,
) -> dict:
    """Yeniden kodlanan görseller, çıktının piksel boyutunda
    karşılaştırılır. `sample` en kötü görselin yan yana halidir."""
    rows = []
    worst_pair = None

    with pikepdf.open(source) as original, pikepdf.open(output) as compressed:
        for page, name, before, after in _image_pairs(original, compressed):
            if before.read_raw_bytes() == after.read_raw_bytes() or (
                # Aynı boyutta kayıpsız yazılan görselin pikselleri değişmez.
                after.get("/Filter") != Name.DCTDecode
                and _pixel_size(before) == _pixel_size(after)
            ):
                continue

            target = _pixel_size(after)
            old = _open_image(before, target)
            new = _open_image(after, target)

            if old is not None and new is not None:
                resized = old.convert("RGB").resize(
                    new.size,
                    Image.Resampling.LANCZOS,
                )
                mean, p95 = delta_e(resized, new)
                row = {
                    "page": page,
                    "name": name,
                    "source_size": list(_pixel_size(before)),
                    "output_size": list(new.size),
                    "mean_delta_e": mean,
                    "p95_delta_e": p95,
                }

                if not rows or p95 > max(r["p95_delta_e"] for r in rows):
                    worst_pair = (resized, new.convert("RGB"))

                rows.append(row)

    if sample is not None and worst_pair is not None:
        _save_side_by_side(*worst_pair, sample)

    rows.sort(key=lambda row: row["p95_delta_e"], reverse=True)

    return {
        "changed": len(rows),
        "mean_delta_e": (
            round(sum(row["mean_delta_e"] for row in rows) / len(rows), 2)
            if rows
            else None
        ),
        "worst_p95_delta_e": rows[0]["p95_delta_e"] if rows else None,
        "worst": rows[:WORST_IMAGES],
    }


def measure_pages(source: Path, output: Path) -> dict:
    """Sayfaların düşük DPI çizimleri arasındaki fark."""
    from pdf_reme.infrastructure.pdf.pdf_page_renderer import (
        open_document,
        render_page,
        render_size,
        visible_page_size,
    )

    with (
        pikepdf.open(source) as pdf,
        open_document(source) as before,
        open_document(output) as after,
    ):
        count = len(pdf.pages)
        indexes = sorted(
            {
                round(step * (count - 1) / max(1, MAX_COMPARED_PAGES - 1))
                for step in range(MAX_COMPARED_PAGES)
            }
        )
        results = []

        for index in indexes:
            size = render_size(*visible_page_size(pdf.pages[index]), PAGE_DPI)
            results.append(
                delta_e(
                    render_page(before, index, size),
                    render_page(after, index, size),
                )
            )

    return {
        "compared": len(results),
        "mean_delta_e": round(
            sum(mean for mean, _ in results) / len(results),
            3,
        ),
        "worst_p95_delta_e": max(p95 for _, p95 in results),
    }


def _pixel_size(raw_image) -> tuple[int, int]:
    return int(raw_image.Width), int(raw_image.Height)


def _open_image(
    raw_image,
    target: tuple[int, int],
) -> Image.Image | None:
    """Görsel, motorun okuyucusuyla açılır; okunamıyorsa None."""
    from pdf_reme.infrastructure.pdf.pdf_image_optimizer import decode_image
    from pdf_reme.infrastructure.pdf.pdf_image_support import (
        inspect_image,
        read_image_source,
    )

    support = inspect_image(raw_image)

    if support.unsupported_reason is not None:
        return None

    return decode_image(read_image_source(raw_image, support), target)[0]


def _image_pairs(
    original: pikepdf.Pdf,
    compressed: pikepdf.Pdf,
):
    """Sayfa ve form kaynaklarında aynı adı taşıyan görsel çiftleri."""
    seen = set()

    def walk(before, after, page):
        for name, item in before.get("/XObject", {}).items():
            if item.objgen in seen:
                continue

            seen.add(item.objgen)
            other = after.XObject[name]

            if item.get("/Subtype") == Name.Image:
                yield page, str(name), item, other
            elif item.get("/Subtype") == Name.Form:
                yield from walk(
                    item.get("/Resources", {}),
                    other.get("/Resources", {}),
                    page,
                )

    for number, (before, after) in enumerate(
        zip(original.pages, compressed.pages),
        start=1,
    ):
        yield from walk(before.resources, after.resources, number)


def _save_side_by_side(
    source: Image.Image,
    output: Image.Image,
    path: Path,
) -> None:
    """Solda kaynak (çıktı boyutuna küçültülmüş), sağda çıktı."""
    source, output = source.copy(), output.copy()
    source.thumbnail((_SAMPLE_SIDE, _SAMPLE_SIDE))
    output.thumbnail((_SAMPLE_SIDE, _SAMPLE_SIDE))
    sheet = Image.new("RGB", (source.width * 2 + 16, source.height), "red")
    sheet.paste(source, (0, 0))
    sheet.paste(output, (source.width + 16, 0))
    sheet.save(path)
