"""Tek bir görseli plana göre küçültür ve yeniden kodlar.

Bellekteki örnekler her zaman PDF'in gördüğü ham değerlerdir. Pillow CMYK
JPEG'i okurken ve yazarken ters çevirdiği için yalnızca orada düzeltilir.
"""

from io import BytesIO
from threading import Lock

from PIL import (
    Image,
    ImageChops,
    Jpeg2KImagePlugin,
    JpegImagePlugin,
)

from pdf_reme.application.compression.optimization import (
    ImageOptimizationResult,
    ImageSource,
)
from pdf_reme.application.compression.plan import (
    ImageCompressionAction,
    ImageCompressionPlan,
)
from pdf_reme.application.pdf_analysis import ImageEncoding
from pdf_reme.infrastructure.pdf.pdf_image_support import (
    IMAGE_MODES,
)
from pdf_reme.infrastructure.pdf.pdf_stream_optimizer import (
    MAX_FLATE_LEVEL,
    png_predictor_data,
)

# Bir görsel için bellekte açılacak en çok piksel (RGB'de ~300 MB).
MAX_DECODED_PIXELS = 100_000_000
# Sınıra sığmayan görselde, hedefin bu oranı kadar küçüğü de kabul edilir.
_RELAXED_TARGET = 0.85
_JPEG_SCALES = (8, 4, 2, 1)
_MAX_JPX_REDUCTION = 5
# Pillow JPEG yazarken ve JPEG 2000 açarken bütün iş parçacıklarını durdurur;
# büyük görselde arayüz takılır. Aynı pikselleri veren `large_image_codec`
# durdurmaz ama belleğe ~30 MB ekler; yalnızca bu boyuttan sonra yüklenir.
_LARGE_IMAGE_PIXELS = 4_000_000
_LARGE_IMAGE_MODES = ("L", "RGB")
# Pillow'da kalan işler sırayla yapılır: art arda gelirlerse arayüze
# hiç sıra kalmaz. Zaten birbirlerini beklediklerinden süre uzamaz.
_GIL_BOUND = Lock()
_JPX_CODESTREAM_START = b"\xff\x4f\xff\x51"
_JPX_TILE_PART = b"\xff\x90"
_JPX_TILE_PART_HEADER_BYTES = 12

# Pillow'un renk alt örnekleme değerleri: 4:4:4 (tam renk), 4:2:2, 4:2:0.
_FULL_CHROMA = 0
_HALF_CHROMA = 2
_KNOWN_SAMPLINGS = (_FULL_CHROMA, 1, _HALF_CHROMA)

# Yan yana eş piksellerin oranı: çizim, grafik ve ekran görüntüsünde
# yüksek, fotoğraf ve taramada düşüktür.
_DRAWING_FLATNESS = 0.5
_LOSSLESS_FLATNESS = 0.2
# Kayıpsız veri bu kadar büyükse bile JPEG'e yeğlenir.
_LOSSLESS_TOLERANCE = 1.15
# En iyi kayıpsız kodlama yavaştır: hızlı düzeyde sıkıştırılan eşit aralıklı
# satır şeritleri JPEG'in bu katını aşıyorsa denenmez. Hızlı düzeyin çıktısı
# en iyiden en çok üçte bir büyüktür.
_LOSSLESS_BANDS = 8
_LOSSLESS_BAND_ROWS = 64
_LOSSLESS_TRIAL_LEVEL = 3
_HOPELESS_LOSSLESS_RATIO = 2.3
# Kalite kaybına değmeyecek kazançta kaynak korunur.
MAX_RESIZED_RATIO = 0.95
MAX_RECOMPRESSED_RATIO = 0.90


class PdfImageOptimizer:
    def optimize(
        self,
        source: ImageSource,
        plan: ImageCompressionPlan,
    ) -> ImageOptimizationResult:
        """`target_quality` None ise yalnızca kayıpsız kodlanır.
        Okunamayan görselde OSError veya ValueError verir."""
        if plan.action == ImageCompressionAction.KEEP:
            return ImageOptimizationResult()

        size = (source.width_px, source.height_px)
        target = (plan.target_width_px, plan.target_height_px)

        if size != (plan.source_width_px, plan.source_height_px):
            raise ValueError(
                "Planlanan ve gerçek görsel boyutu uyuşmuyor."
            )

        if not (0 < target[0] <= size[0] and 0 < target[1] <= size[1]):
            raise ValueError("Hedef görsel boyutu geçersiz.")

        image, sampling = decode_image(source, target)
        # Sınıra sığması için hedeften küçük açılan görsel büyütülmez.
        target = (min(target[0], image.width), min(target[1], image.height))

        if image.size != target:
            image = image.resize(target, Image.Resampling.LANCZOS)

        # Kaynağın profili ve yorumu çıktıya kopyalanmaz.
        image.info = {}
        resized = target != size
        encoding, data = encode_image(image, plan.target_quality, sampling)
        limit = MAX_RESIZED_RATIO if resized else MAX_RECOMPRESSED_RATIO

        # Aynı boyutta kayıpsız sıkıştırmayı akış optimizer'ı yapar.
        if len(data) > source.stream_size_bytes * limit or (
            not resized
            and encoding == source.encoding == ImageEncoding.SAMPLES
        ):
            return ImageOptimizationResult()

        return ImageOptimizationResult(
            changed=True,
            encoding=encoding,
            data=data,
            components=source.components,
            width_px=target[0],
            height_px=target[1],
            resized=resized,
        )


def decoded_pixels(
    encoding: ImageEncoding,
    size: tuple[int, int],
    target: tuple[int, int],
) -> int:
    """Hedefe küçültmek için bellekte açılacak piksel sayısı."""
    if encoding == ImageEncoding.SAMPLES:
        scale = 1
    elif encoding == ImageEncoding.JPX:
        scale = 1 << _jpx_reduction(size, target)
    else:
        scale = _jpeg_scale(size, _jpeg_target(size, target))

    return _scaled_area(size, scale)


def _scaled_area(size: tuple[int, int], scale: int) -> int:
    return -(-size[0] // scale) * -(-size[1] // scale)


def _jpeg_scale(
    size: tuple[int, int],
    target: tuple[int, int],
) -> int:
    """JPEG çözücünün hedefin altına inmeden küçültebileceği oran."""
    ratio = min(size[0] // target[0], size[1] // target[1])

    return next((scale for scale in _JPEG_SCALES if ratio >= scale), 1)


def _jpeg_target(
    size: tuple[int, int],
    target: tuple[int, int],
) -> tuple[int, int]:
    if (
        target == size
        or _scaled_area(size, _jpeg_scale(size, target)) <= MAX_DECODED_PIXELS
    ):
        return target

    return (
        max(1, round(target[0] * _RELAXED_TARGET)),
        max(1, round(target[1] * _RELAXED_TARGET)),
    )


def _jpx_reduction(
    size: tuple[int, int],
    target: tuple[int, int],
) -> int:
    ratio = min(size[0] // target[0], size[1] // target[1])

    return min(_MAX_JPX_REDUCTION, ratio.bit_length() - 1)


def decode_image(
    source: ImageSource,
    target: tuple[int, int],
) -> tuple[Image.Image, int]:
    """(görsel, korunacak renk alt örneklemesi)."""
    size = (source.width_px, source.height_px)

    if decoded_pixels(source.encoding, size, target) > MAX_DECODED_PIXELS:
        raise ValueError("Görsel bellekte açılamayacak kadar büyük.")

    if source.encoding == ImageEncoding.SAMPLES:
        return _from_samples(source, size), _FULL_CHROMA

    if source.encoding == ImageEncoding.JPX:
        return _open_jpx(source.data, size, target), _FULL_CHROMA

    image = JpegImagePlugin.JpegImageFile(BytesIO(source.data))
    sampling = JpegImagePlugin.get_sampling(image)
    image.draft(None, _jpeg_target(size, target))
    image.load()

    if image.mode == "CMYK":
        image = ImageChops.invert(image)

    return image, sampling if sampling in _KNOWN_SAMPLINGS else _FULL_CHROMA


def _from_samples(
    source: ImageSource,
    size: tuple[int, int],
) -> Image.Image:
    mode = IMAGE_MODES[source.components]

    if source.palette is None:
        return Image.frombytes(mode, size, source.data)

    image = Image.frombytes("P", size, source.data)
    image.putpalette(
        source.palette
        if mode == "RGB"
        else bytes(value for value in source.palette for _ in range(3))
    )

    return image.convert(mode)


def _open_jpx(
    data: bytes,
    size: tuple[int, int],
    target: tuple[int, int],
) -> Image.Image:
    data = _without_tile_part_counts(data)

    # Dosyada istenen kadar çözünürlük düzeyi olmayabilir.
    for reduction in range(_jpx_reduction(size, target), -1, -1):
        if _scaled_area(size, 1 << reduction) > MAX_DECODED_PIXELS:
            break

        image = Jpeg2KImagePlugin.Jpeg2KImageFile(BytesIO(data))

        if reduction == 0 and _is_large(image):
            from pdf_reme.infrastructure.pdf import large_image_codec

            decoded = large_image_codec.decode_jpx(data, image)

            if decoded is not None:
                return decoded

        image.reduce = reduction

        try:
            with _GIL_BOUND:
                image.load()

            return image
        except OSError:
            continue

    raise OSError("JPEG 2000 görseli açılamadı.")


def _is_large(image: Image.Image) -> bool:
    return (
        image.mode in _LARGE_IMAGE_MODES
        and image.width * image.height >= _LARGE_IMAGE_PIXELS
    )


def _without_tile_part_counts(data: bytes) -> bytes:
    """Acrobat'ın JPEG 2000 kodlayıcısı parça sayısını bir eksik yazar ve
    OpenJPEG görseli reddeder. 0, standartta "bilinmiyor" demektir."""
    fixed = bytearray(data)
    # Kod akışının başlangıç işaretinden sonraki ilk alan.
    position = data.find(_JPX_CODESTREAM_START) + 2

    while position < len(data) and data[position:position + 2] != _JPX_TILE_PART:
        position += 2 + int.from_bytes(data[position + 2:position + 4], "big")

    while data[position:position + 2] == _JPX_TILE_PART:
        length = int.from_bytes(data[position + 6:position + 10], "big")

        if not _JPX_TILE_PART_HEADER_BYTES <= length <= len(data) - position:
            break

        fixed[position + 11] = 0
        position += length

    return bytes(fixed)


def encode_image(
    image: Image.Image,
    quality: int | None,
    sampling: int,
) -> tuple[ImageEncoding, bytes]:
    if quality is None:
        return ImageEncoding.SAMPLES, _lossless(image)

    flatness = _flatness(image)
    jpeg = _jpeg(image, quality, sampling, flatness)

    if flatness > _LOSSLESS_FLATNESS and _lossless_may_win(image, len(jpeg)):
        lossless = _lossless(image)

        if _prefers_lossless(len(lossless), len(jpeg)):
            return ImageEncoding.SAMPLES, lossless

    return ImageEncoding.JPEG, jpeg


def encoded_sizes(
    image: Image.Image,
    qualities: tuple[int, ...],
    sampling: int,
) -> tuple[int, ...]:
    """`encode_image`in her kalitede vereceği boyut. Kaliteden bağımsız
    olan kayıpsız deneme bir kez yapılır."""
    flatness = _flatness(image)
    sizes = tuple(
        len(_jpeg(image, quality, sampling, flatness)) for quality in qualities
    )

    if flatness <= _LOSSLESS_FLATNESS or not _lossless_may_win(
        image, max(sizes)
    ):
        return sizes

    lossless = len(_lossless(image))

    return tuple(
        lossless if _prefers_lossless(lossless, size) else size
        for size in sizes
    )


def _jpeg(
    image: Image.Image,
    quality: int,
    sampling: int,
    flatness: float,
) -> bytes:
    if image.mode == "CMYK":
        image, sampling = ImageChops.invert(image), _FULL_CHROMA
    elif flatness <= _DRAWING_FLATNESS:
        sampling = _HALF_CHROMA

    if _is_large(image):
        from pdf_reme.infrastructure.pdf import large_image_codec

        return large_image_codec.encode_jpeg(image, quality, sampling)

    output = BytesIO()
    with _GIL_BOUND:
        image.save(
            output,
            "JPEG",
            quality=quality,
            subsampling=sampling,
            optimize=True,
            progressive=True,
        )

    return output.getvalue()


def _prefers_lossless(lossless_size: int, jpeg_size: int) -> bool:
    return lossless_size <= jpeg_size * _LOSSLESS_TOLERANCE


def _lossless(image: Image.Image, level: int = MAX_FLATE_LEVEL) -> bytes:
    return png_predictor_data(
        image.tobytes(), len(image.getbands()), image.width, level
    )


def _lossless_may_win(image: Image.Image, jpeg_size: int) -> bool:
    width, height = image.size
    rows = _LOSSLESS_BANDS * _LOSSLESS_BAND_ROWS

    if height <= rows:
        estimate = len(_lossless(image, _LOSSLESS_TRIAL_LEVEL))
    else:
        step = (height - _LOSSLESS_BAND_ROWS) // (_LOSSLESS_BANDS - 1)
        sampled = sum(
            len(
                _lossless(
                    image.crop((0, top, width, top + _LOSSLESS_BAND_ROWS)),
                    _LOSSLESS_TRIAL_LEVEL,
                )
            )
            for top in range(0, step * _LOSSLESS_BANDS, step)
        )
        estimate = sampled * height / rows

    return estimate <= jpeg_size * _HOPELESS_LOSSLESS_RATIO


def _flatness(image: Image.Image) -> float:
    width, height = image.size

    if width < 2:
        return 0.0

    gray = image.convert("L")
    difference = ImageChops.difference(
        gray.crop((0, 0, width - 1, height)),
        gray.crop((1, 0, width, height)),
    )

    return difference.histogram()[0] / ((width - 1) * height)
