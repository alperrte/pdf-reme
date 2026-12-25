import random
import zlib
from dataclasses import replace
from io import BytesIO

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageStat, JpegImagePlugin

from pdf_reme.application.compression.optimization import (
    ImageSource,
)
from pdf_reme.application.compression.plan import (
    ImageCompressionAction,
    ImageCompressionPlan,
)
from pdf_reme.application.pdf_analysis import ImageEncoding
from pdf_reme.infrastructure.pdf import pdf_image_optimizer
from pdf_reme.infrastructure.pdf.pdf_image_optimizer import (
    PdfImageOptimizer,
    decoded_pixels,
    encode_image,
    encoded_sizes,
)
from pdf_reme.infrastructure.pdf.pdf_stream_optimizer import (
    png_predictor_data,
)

SIZE = (400, 300)
# JPEG'in fotoğrafta kanal ortalamasında bırakabileceği en büyük fark.
COLOR_TOLERANCE = 3


def _photo(mode="RGB", size=SIZE):
    """Yumuşak geçişli, hafif gürültülü, belirgin renkli görsel."""
    bands = [
        Image.linear_gradient("L").rotate(angle).resize(size)
        for angle in (0, 90, 180, 270)
    ][: len(Image.new(mode, (1, 1)).getbands())]
    noise = Image.effect_noise(size, 12)

    return Image.merge(
        mode,
        [
            ImageChops.add(band, noise, offset=-128 + 20 * index)
            for index, band in enumerate(bands)
        ],
    )


def _source(image, encoding=ImageEncoding.JPEG, **save_options):
    if encoding == ImageEncoding.SAMPLES:
        data = image.tobytes()
        size = len(zlib.compress(data))
    else:
        output = BytesIO()
        image.save(
            output,
            "JPEG" if encoding == ImageEncoding.JPEG else "JPEG2000",
            **save_options,
        )
        data = output.getvalue()
        size = len(data)

    return ImageSource(
        encoding=encoding,
        components=len(image.getbands()),
        width_px=image.width,
        height_px=image.height,
        data=data,
        stream_size_bytes=size,
    )


def _plan(target=SIZE, quality=60, planned_size=SIZE, action=None):
    if action is None:
        action = (
            ImageCompressionAction.RECOMPRESS
            if target == planned_size
            else ImageCompressionAction.DOWNSAMPLE
        )

    return ImageCompressionPlan(
        object_id="10 0 R",
        action=action,
        source_width_px=planned_size[0],
        source_height_px=planned_size[1],
        target_width_px=target[0],
        target_height_px=target[1],
        source_dpi=400.0,
        target_dpi=200.0,
        target_quality=quality,
        reason="test",
    )


def _optimize(source, *args, **options):
    return PdfImageOptimizer().optimize(source, _plan(*args, **options))


def test_keep_changes_nothing():
    result = _optimize(
        _source(_photo(), quality=95), action=ImageCompressionAction.KEEP
    )

    assert not result.changed


@pytest.mark.parametrize("target", [SIZE, (200, 150), (90, 70)])
@pytest.mark.parametrize("mode", ["RGB", "L", "CMYK"])
@pytest.mark.parametrize("encoding", ImageEncoding)
def test_colors_survive_every_encoding(encoding, mode, target):
    image = _photo(mode)
    options = {"quality": 95} if encoding == ImageEncoding.JPEG else {}

    result = _optimize(_source(image, encoding, **options), target)

    assert result.changed
    assert result.resized == (target != SIZE)
    assert result.encoding == ImageEncoding.JPEG
    assert (result.width_px, result.height_px) == target

    with Image.open(BytesIO(result.data)) as output:
        assert (output.mode, output.size) == (mode, target)
        # Pillow yazarken ve okurken aynı ters çevirmeyi yapar; kodlayıcı
        # ham PDF değerini koruduğu için çıktı burada ters görünür.
        actual = (
            ImageChops.invert(output)
            if mode == "CMYK" and encoding != ImageEncoding.JPEG
            else output
        )
        expected = image.resize(target, Image.Resampling.LANCZOS)

        assert ImageStat.Stat(actual).mean == pytest.approx(
            ImageStat.Stat(expected).mean, abs=COLOR_TOLERANCE
        )


def test_drawing_stays_lossless():
    """Az renkli çizimde JPEG hem büyük hem de lekeli olurdu."""
    drawing = Image.new("RGB", SIZE, "white")

    for x in range(0, SIZE[0], 40):
        drawing.paste((200, 30, 30), (x, 0, x + 8, SIZE[1]))

    result = _optimize(_source(drawing, quality=100, subsampling=0))

    assert result.encoding == ImageEncoding.SAMPLES
    assert len(result.data) < 2000


def test_large_drawing_stays_lossless():
    drawing = Image.new("RGB", (400, 1200), "white")
    drawing.paste("navy", (50, 100, 350, 1100))

    result = _optimize(_source(drawing), (200, 600), planned_size=drawing.size)

    assert result.encoding == ImageEncoding.SAMPLES


def test_large_mixed_page_skips_the_slow_lossless_encoding(monkeypatch):
    page = Image.new("RGB", (400, 1200), "white")
    page.paste(_photo(size=(400, 800)), (0, 0))
    encoded_rows = []

    def record(data, components, width, level):
        encoded_rows.append(len(data) // (components * width))
        return png_predictor_data(data, components, width, level)

    monkeypatch.setattr(pdf_image_optimizer, "png_predictor_data", record)
    result = _optimize(
        _source(page, quality=95), page.size, planned_size=page.size
    )

    assert result.encoding == ImageEncoding.JPEG
    assert encoded_rows
    assert max(encoded_rows) < page.height


def test_unchanged_lossless_samples_are_left_to_the_stream_optimizer():
    drawing = Image.new("L", SIZE, 255)
    drawing.paste(0, (20, 20, 200, 40))

    assert not _optimize(_source(drawing, ImageEncoding.SAMPLES)).changed


def test_soft_mask_is_resized_without_jpeg():
    result = _optimize(
        _source(_photo("L"), ImageEncoding.SAMPLES), (200, 150), None
    )

    assert result.changed
    assert result.encoding == ImageEncoding.SAMPLES


def test_palette_is_resolved_before_resizing():
    palette = bytes((250, 0, 0)) + bytes((0, 0, 250)) + bytes(254 * 3)
    source = ImageSource(
        encoding=ImageEncoding.SAMPLES,
        components=3,
        width_px=SIZE[0],
        height_px=SIZE[1],
        data=bytes(
            random.Random(5).choices([0, 1], k=SIZE[0] * SIZE[1])
        ),
        stream_size_bytes=50_000,
        palette=palette,
    )

    result = _optimize(source, (100, 75))

    with Image.open(BytesIO(result.data)) as output:
        red, green, blue = ImageStat.Stat(output).mean

    # İndeksler değil renkler ortalanır: kırmızı ile mavinin arası.
    assert red == pytest.approx(125, abs=10)
    assert blue == pytest.approx(125, abs=10)
    assert green < 10


@pytest.mark.parametrize(
    ("target", "quality"), [(SIZE, 85), ((390, 292), 88)]
)
def test_small_gain_is_not_worth_the_quality_loss(target, quality):
    source = _source(_photo(), quality=80)

    assert not _optimize(source, target, quality).changed


def test_source_dimension_mismatch_is_rejected():
    with pytest.raises(ValueError, match="uyuşmuyor"):
        _optimize(_source(_photo()), (100, 100), planned_size=(300, 300))


@pytest.mark.parametrize("target", [(401, 300), (400, 301), (0, 10)])
def test_invalid_target_is_rejected(target):
    with pytest.raises(ValueError, match="Hedef"):
        _optimize(_source(_photo()), target)


def test_corrupt_source_is_an_error():
    source = _source(_photo())
    broken = replace(source, data=source.data[:-4000])

    with pytest.raises(OSError):
        _optimize(broken, (200, 150))


def test_memory_limit_applies_to_decoded_size(monkeypatch):
    """Sınırı aşan JPEG, küçülterek açılabiliyorsa yine işlenir."""
    monkeypatch.setattr(pdf_image_optimizer, "MAX_DECODED_PIXELS", 40_000)
    source = _source(_photo(), quality=95)

    assert _optimize(source, (200, 150)).changed
    # Hedef yarıdan büyükse, sınırlı bir küçülme kabul edilir.
    relaxed = _optimize(source, (230, 172))
    assert (relaxed.width_px, relaxed.height_px) == (200, 150)

    with pytest.raises(ValueError, match="bellekte"):
        _optimize(source, (390, 290))

    with pytest.raises(ValueError, match="bellekte"):
        _optimize(_source(_photo(), ImageEncoding.SAMPLES), (200, 150))


def test_decoded_pixels_follow_the_decoder_scale():
    assert decoded_pixels(ImageEncoding.JPEG, (800, 800), (100, 100)) == 10_000
    assert decoded_pixels(ImageEncoding.JPX, (800, 800), (200, 200)) == 40_000
    assert (
        decoded_pixels(ImageEncoding.SAMPLES, (800, 800), (100, 100))
        == 640_000
    )


@pytest.mark.parametrize("sampling", [0, 2])
def test_photo_loses_only_colour_resolution(sampling):
    """Fotoğrafta renk çözünürlüğünün yarısı gözle fark edilmez."""
    source = _source(_photo(), quality=95, subsampling=sampling)

    with Image.open(BytesIO(_optimize(source).data)) as output:
        assert JpegImagePlugin.get_sampling(output) == 2


def test_small_coloured_cells_do_not_fade():
    """Renk alt örneklemesi 3 piksellik renkli kareleri soldururdu."""
    yellow, blue = (250, 230, 20), (20, 60, 170)
    cells = Image.new("RGB", (120, 120))
    cells.putdata(
        [
            yellow if (x + y) % 2 else blue
            for y in range(120)
            for x in range(120)
        ]
    )
    source = cells.resize((360, 360), Image.Resampling.NEAREST)

    result = _optimize(
        _source(source, quality=98, subsampling=0),
        (360, 360),
        planned_size=(360, 360),
    )

    assert result.changed

    output = (
        Image.open(BytesIO(result.data))
        if result.encoding == ImageEncoding.JPEG
        else source
    )
    red, _, blue_band = output.convert("RGB").getpixel((184, 181))

    # Sarı karenin merkezi mavi komşularına karışmaz.
    assert red > 200
    assert blue_band < 80


def _drawing():
    image = Image.new("RGB", SIZE, "white")
    draw = ImageDraw.Draw(image)

    for offset in range(0, SIZE[1], 20):
        draw.line((0, offset, SIZE[0], offset), fill="navy", width=2)

    return image


@pytest.mark.parametrize("draw", [_photo, _drawing])
def test_sizes_for_several_qualities_match_the_encoder(draw):
    image = draw()
    qualities = (40, 75, 95)

    assert encoded_sizes(image, qualities, 2) == tuple(
        len(encode_image(image, quality, 2)[1]) for quality in qualities
    )


@pytest.mark.parametrize("mode", ["RGB", "L"])
@pytest.mark.parametrize("sampling", [0, 1, 2])
def test_large_jpeg_has_the_same_pixels_as_the_small_image_path(
    monkeypatch, mode, sampling
):
    image = _photo(mode)
    pillow = pdf_image_optimizer._jpeg(image, 72, sampling, flatness=1.0)
    monkeypatch.setattr(pdf_image_optimizer, "_LARGE_IMAGE_PIXELS", 0)
    opencv = pdf_image_optimizer._jpeg(image, 72, sampling, flatness=1.0)

    with (
        Image.open(BytesIO(pillow)) as expected,
        Image.open(BytesIO(opencv)) as actual,
    ):
        assert actual.info["progressive"]
        assert actual.mode == mode
        # Tek kanalda alt örneklemenin etkisi yoktur.
        assert mode == "L" or actual.layer == expected.layer
        assert actual.tobytes() == expected.tobytes()


@pytest.mark.parametrize("mode", ["RGB", "L", "CMYK"])
def test_large_jpeg_2000_has_the_same_pixels_as_the_small_image_path(
    monkeypatch, mode
):
    source = _source(_photo(mode), ImageEncoding.JPX, irreversible=True)
    expected, _ = pdf_image_optimizer.decode_image(source, SIZE)
    monkeypatch.setattr(pdf_image_optimizer, "_LARGE_IMAGE_PIXELS", 0)
    actual, _ = pdf_image_optimizer.decode_image(source, SIZE)

    assert (actual.mode, actual.size) == (mode, SIZE)
    assert actual.tobytes() == expected.tobytes()


def test_broken_large_jpeg_2000_is_an_error(monkeypatch):
    monkeypatch.setattr(pdf_image_optimizer, "_LARGE_IMAGE_PIXELS", 0)
    source = _source(_photo(), ImageEncoding.JPX)
    broken = replace(source, data=source.data[: len(source.data) // 2])

    with pytest.raises(OSError):
        pdf_image_optimizer.decode_image(broken, SIZE)
