import random
import zlib
from io import BytesIO

import pikepdf
import pytest
from pikepdf import Name
from PIL import Image, ImageDraw

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.application.pdf_analysis import ImageEncoding, ImageSample
from pdf_reme.infrastructure.pdf import pdf_image_sampling
from pdf_reme.infrastructure.pdf.pdf_analysis_service import (
    PdfAnalysisService,
)
from pdf_reme.infrastructure.pdf.pdf_compression_estimator import (
    PdfCompressionEstimator,
)
from pdf_reme.infrastructure.pdf.pdf_image_optimizer import encode_image
from pdf_reme.infrastructure.pdf.pdf_image_sampling import (
    sample_images,
    sampled_bits_per_pixel,
)

SIZE = (1200, 1600)


def _page_image(seed, density=60):
    """Metin satırlarına benzeyen, hafif grenli sayfa."""
    randomizer = random.Random(seed)
    image = Image.new("RGB", SIZE, "ivory")
    draw = ImageDraw.Draw(image)

    for top in range(60, SIZE[1] - 60, 30):
        for _ in range(density):
            left = randomizer.randrange(60, SIZE[0] - 90)
            draw.rectangle(
                (left, top, left + randomizer.randrange(3, 14), top + 14),
                fill=(20, 20, randomizer.randrange(90)),
            )

    grain = Image.effect_noise(SIZE, 20).convert("RGB")

    return Image.blend(image, grain, 0.05)


def _stream(pdf, image, encoding=ImageEncoding.JPEG):
    if encoding == ImageEncoding.SAMPLES:
        data, name = zlib.compress(image.tobytes()), Name.FlateDecode
    else:
        output = BytesIO()
        image.save(output, "JPEG", quality=92)
        data, name = output.getvalue(), Name.DCTDecode

    return pdf.make_stream(
        data,
        Type=Name.XObject,
        Subtype=Name.Image,
        Width=image.width,
        Height=image.height,
        ColorSpace=Name.DeviceRGB,
        BitsPerComponent=8,
        Filter=name,
    )


def _document(path, images, encodings=None):
    with pikepdf.Pdf.new() as pdf:
        for index, image in enumerate(images):
            page = pdf.add_blank_page(page_size=(432, 576))
            encoding = (encodings or {}).get(index, ImageEncoding.JPEG)
            page.Resources.XObject = pikepdf.Dictionary(
                Im=_stream(pdf, image, encoding)
            )
            page.Contents = pdf.make_stream(b"q 432 0 0 576 0 0 cm /Im Do Q")

        pdf.save(path)

    return path


def _samples(path):
    images = PdfAnalysisService().analyze(path).images

    return [image for image in images if image.sample is not None]


@pytest.mark.parametrize("scale", [0.4, 0.7, 1.0])
@pytest.mark.parametrize("quality", [55, 80])
def test_density_follows_the_encoder(tmp_path, scale, quality):
    image = _page_image(1)
    [measured] = _samples(_document(tmp_path / "page.pdf", [image]))
    target = tuple(round(side * scale) for side in SIZE)
    _, data = encode_image(
        image.resize(target, Image.Resampling.LANCZOS), quality, 2
    )

    density = sampled_bits_per_pixel(measured.sample, scale, quality)
    lower, upper = PdfCompressionEstimator._SAMPLED_SPREAD

    # Tahmin aralığı gerçek sonucu içerir.
    assert (
        density * lower
        < len(data) * 8 / (target[0] * target[1])
        < density * upper
    )


def test_blank_and_dense_pages_differ(tmp_path):
    blank = Image.new("RGB", SIZE, "white")
    ImageDraw.Draw(blank).rectangle((0, 0, 9, 9), fill="black")
    path = _document(tmp_path / "pages.pdf", [blank, _page_image(2)])

    densities = [
        sampled_bits_per_pixel(image.sample, 1.0, 72)
        for image in sorted(
            _samples(path), key=lambda image: image.stream_size_bytes
        )
    ]

    assert densities[0] < 0.2 < densities[1]


def test_measured_points_are_returned_unchanged():
    sample = ImageSample(
        scales=(0.25, 0.5, 1.0),
        qualities=(50, 72, 90),
        bits_per_pixel=((2.0, 3.0, 5.0), (1.5, 2.0, 4.0), (1.0, 1.5, 3.0)),
    )

    for scale, row in zip(sample.scales, sample.bits_per_pixel):
        for quality, value in zip(sample.qualities, row):
            assert sampled_bits_per_pixel(
                sample, scale, quality
            ) == pytest.approx(value)

    between = sampled_bits_per_pixel(sample, 0.7, 60)
    assert 1.0 < between < 2.0
    # En küçük ölçeğin çok altındaki istek sınırsız kestirilmez.
    assert sampled_bits_per_pixel(sample, 0.001, 50) == pytest.approx(
        sampled_bits_per_pixel(sample, 0.125, 50)
    )


def test_every_encoding_is_represented(tmp_path):
    images = [_page_image(seed) for seed in range(10)]
    path = _document(
        tmp_path / "mixed.pdf",
        images,
        {9: ImageEncoding.SAMPLES},
    )

    encodings = [image.encoding for image in _samples(path)]

    assert ImageEncoding.SAMPLES in encodings
    assert ImageEncoding.JPEG in encodings
    assert len(encodings) < len(images)


def test_small_images_are_not_sampled(tmp_path):
    small = Image.effect_noise((20, 20), 40).convert("RGB")
    path = _document(tmp_path / "small.pdf", [small])

    assert _samples(path) == []


def test_images_beyond_the_pixel_budget_are_skipped(tmp_path, monkeypatch):
    path = _document(tmp_path / "page.pdf", [_page_image(3)])
    monkeypatch.setattr(pdf_image_sampling, "_PIXEL_BUDGET", 1000)

    assert _samples(path) == []


def test_unreadable_image_is_left_without_a_sample(tmp_path, caplog):
    path = _document(tmp_path / "page.pdf", [_page_image(4)])
    images = PdfAnalysisService().analyze(path).images

    with pikepdf.Pdf.new() as pdf:
        broken = pdf.make_stream(b"bozuk", Subtype=Name.Image)

        assert sample_images(images, lambda _: broken, CancellationToken()) == {}

    assert "Görsel örneklenemedi" in caplog.text


def test_sampling_is_cancellable(tmp_path):
    path = _document(tmp_path / "page.pdf", [_page_image(5)])
    images = PdfAnalysisService().analyze(path).images
    token = CancellationToken()
    token.cancel()

    with pytest.raises(CompressionCancelled):
        sample_images(images, lambda _: None, token)
