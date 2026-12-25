"""Boyut tahmini için görselin bir bölümünü gerçek kodlayıcıyla ölçer."""

import logging
import math
from collections.abc import Callable

import pikepdf
from PIL import Image

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.optimization import ImageSource
from pdf_reme.application.pdf_analysis import (
    ImageEncoding,
    ImageSample,
    PdfImageAnalysis,
)
from pdf_reme.infrastructure.pdf.pdf_image_optimizer import (
    decode_image,
    decoded_pixels,
    encoded_sizes,
)
from pdf_reme.infrastructure.pdf.pdf_image_support import (
    inspect_image,
    read_image_source,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import (
    PDF_OBJECT_ERRORS,
)

logger = logging.getLogger(__name__)

# Küçük görseller sonucu değiştirmez; kalanlar arasından seçim yapılır.
_MIN_STREAM_BYTES = 2 * 1024
_MAX_SAMPLES = 6
_MIN_SAMPLES_PER_ENCODING = 2
# Bir analizde açılacak toplam piksel ve tek görselin yaklaşık payı.
_PIXEL_BUDGET = 100_000_000
_MAX_OPENED_PIXELS = 8_000_000

# Görselin her yerinden eşit aralıklı, tam genişlikte satır şeritleri.
_BANDS = 8
_BAND_ROWS = 64
# Hazır profillerin tümü bunun yakınında veya altındadır; çok daha sık
# örneklenmiş görsel baştan küçültülerek açılır.
_SAMPLE_DPI = 200
_SCALES = (0.25, 0.5, 1.0)
_QUALITIES = (50, 72, 90)
# Ölçeklerin altında kalan hedefte dış kestirim güvenilir değildir.
_MIN_RELATIVE_SCALE = 0.5
_QUALITY_SCALE_OFFSET = 10


def sample_images(
    images: list[PdfImageAnalysis],
    raw_image: Callable[[str], pikepdf.Stream],
    token: CancellationToken,
) -> dict[str, ImageSample]:
    """Belgeyi temsil eden birkaç ağır görselin ölçümü, nesne kimliğiyle.
    `raw_image`, kimliği verilen görselin akışını döndürür."""
    samples = {}
    budget = _PIXEL_BUDGET

    for image in _representatives(images):
        token.raise_if_cancelled()
        target = _opened_size(image)
        pixels = decoded_pixels(
            image.encoding, (image.width_px, image.height_px), target
        )

        if pixels > budget:
            continue

        budget -= pixels

        try:
            raw = raw_image(image.object_id)
            source = read_image_source(raw, inspect_image(raw))
            samples[image.object_id] = _sample(source, target)
        except (*PDF_OBJECT_ERRORS, OSError) as error:
            logger.warning("Görsel örneklenemedi: %s", type(error).__name__)

    return samples


def _representatives(
    images: list[PdfImageAnalysis],
) -> list[PdfImageAnalysis]:
    """Her kodlama türünden, bayt payıyla orantılı sıklıkta görsel."""
    groups: dict[ImageEncoding, list[PdfImageAnalysis]] = {}

    for image in images:
        if (
            image.unsupported_reason is None
            and not image.is_soft_mask
            and image.stream_size_bytes >= _MIN_STREAM_BYTES
        ):
            groups.setdefault(image.encoding, []).append(image)

    sizes = {
        encoding: sum(image.stream_size_bytes for image in group)
        for encoding, group in groups.items()
    }
    total = sum(sizes.values())
    chosen = []

    for encoding, group in groups.items():
        count = max(
            _MIN_SAMPLES_PER_ENCODING,
            round(_MAX_SAMPLES * sizes[encoding] / total),
        )
        chosen.extend(_spread(group, sizes[encoding], count))

    return chosen


def _spread(
    images: list[PdfImageAnalysis],
    total_bytes: int,
    count: int,
) -> list[PdfImageAnalysis]:
    """Büyükten küçüğe dizilen baytların eşit aralıklı noktalarına düşen
    görseller: büyükler daha sık seçilir, küçükler de temsil edilir."""
    ordered = sorted(
        images, key=lambda image: image.stream_size_bytes, reverse=True
    )

    if len(ordered) <= count:
        return ordered

    chosen = []
    end = 0

    for image in ordered:
        end += image.stream_size_bytes

        if end > total_bytes * (len(chosen) + 0.5) / count:
            chosen.append(image)

    return chosen


def _opened_size(image: PdfImageAnalysis) -> tuple[int, int]:
    size = (image.width_px, image.height_px)
    ratio = min(1.0, math.sqrt(_MAX_OPENED_PIXELS / (size[0] * size[1])))
    dpi = min(image.effective_dpi_x or 0, image.effective_dpi_y or 0)

    if dpi:
        ratio = min(ratio, _SAMPLE_DPI / dpi)

    return tuple(max(1, round(side * ratio)) for side in size)


def _sample(source: ImageSource, target: tuple[int, int]) -> ImageSample:
    """Okunamayan görselde OSError veya ValueError verir."""
    image, sampling = decode_image(source, target)
    opened_scale = image.width / source.width_px
    bands = _bands(image)
    table = []

    for scale in _SCALES:
        scaled = bands.resize(
            tuple(max(1, round(side * scale)) for side in bands.size),
            Image.Resampling.LANCZOS,
        )
        pixels = scaled.width * scaled.height
        table.append(
            tuple(
                size * 8 / pixels
                for size in encoded_sizes(scaled, _QUALITIES, sampling)
            )
        )

    return ImageSample(
        scales=tuple(scale * opened_scale for scale in _SCALES),
        qualities=_QUALITIES,
        bits_per_pixel=tuple(table),
    )


def sampled_bits_per_pixel(
    sample: ImageSample,
    scale: float,
    quality: int,
) -> float:
    """Kenarı `scale` katına inen görselin, o kalitede piksel başına
    biti. Ölçülen noktaların arası logaritmik doldurulur."""
    scale = max(scale, sample.scales[0] * _MIN_RELATIVE_SCALE)
    qualities = [math.log(quantization_scale(q)) for q in sample.qualities]
    target = math.log(quantization_scale(quality))

    return math.exp(
        _interpolate(
            math.log(scale),
            [math.log(value) for value in sample.scales],
            [
                _interpolate(target, qualities, [math.log(v) for v in row])
                for row in sample.bits_per_pixel
            ],
        )
    )


def quantization_scale(quality: int) -> float:
    """IJG kalite değerinin quantization tablosu ölçeği (%). Yüksek
    kalitede bit sayısı sıfıra yaklaşan ölçekle aynı hızda artmaz."""
    scale = 5000 / quality if quality < 50 else 200 - 2 * quality

    return scale + _QUALITY_SCALE_OFFSET


def _bands(image: Image.Image) -> Image.Image:
    width, height = image.size

    if height <= _BANDS * _BAND_ROWS:
        return image

    bands = Image.new(image.mode, (width, _BANDS * _BAND_ROWS))

    for index in range(_BANDS):
        # Şeritler payların ortasındadır: sayfa kenarı ağır basmaz.
        top = round(height * (index + 0.5) / _BANDS) - _BAND_ROWS // 2
        bands.paste(
            image.crop((0, top, width, top + _BAND_ROWS)),
            (0, index * _BAND_ROWS),
        )

    return bands


def _interpolate(x: float, xs: list[float], ys: list[float]) -> float:
    """Sıralı üç veya daha çok nokta; uçlarda son parça sürdürülür."""
    ascending = xs[0] < xs[-1]
    index = 0

    while index < len(xs) - 2 and (x > xs[index + 1]) == ascending:
        index += 1

    share = (x - xs[index]) / (xs[index + 1] - xs[index])

    return ys[index] + (ys[index + 1] - ys[index]) * share
