"""Tek filtresi FlateDecode olan akışları kayıpsız yeniden sıkıştırır."""

import logging
import os
import zlib
from collections import deque
from collections.abc import Callable, Collection
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from io import BytesIO

import pikepdf
from pikepdf import Dictionary, Name, Stream
from PIL import Image

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.infrastructure.pdf.pdf_image_support import (
    single_item,
)

logger = logging.getLogger(__name__)

# Girdi güvenilmezdir: daha büyük açılan akışa (bomba dahil) dokunulmaz.
MAX_DECODED_BYTES = 128 * 1024 * 1024
_MAX_WORKERS = 4
_FLATE_LEVEL = 9
# /DecodeParms sözlüğünün dosyada kapladığı yaklaşık yer.
_PREDICTOR_DICTIONARY_BYTES = 80
# 10 ve üzeri her değer "her satır kendi PNG filtresini belirtir" demektir.
_PNG_PREDICTOR = 15
# PNG kodlayıcı dört kanalı ayırt etmez: CMYK, RGBA gibi yazılır.
_PNG_MODES = {1: "L", 3: "RGB", 4: "RGBA"}
_PNG_SIGNATURE_BYTES = 8
# Pillow kodlayıcısı satır genişliğiyle orantılı tampon ayırır.
_MAX_PNG_COLUMNS = 1 << 16
# Tahmin örneği akışın ortasından alınır; başı çoğunlukla boş kenardır.
_SAMPLE_BYTES = 64 * 1024
_SAMPLE_BUDGET_BYTES = 1024 * 1024
_SAMPLE_LEAD_BYTES = 4096
_SKIP_CHUNK_BYTES = 1024 * 1024
_DEFLATE_WINDOW_BYTES = 32 * 1024
# Nesne ve xref akışları kayıtta yeniden üretilir; XMP olduğu gibi kalır.
_SKIPPED_TYPES = (Name.ObjStm, Name.XRef, Name.Metadata)
_STREAM_ERRORS = (
    pikepdf.PdfError,
    AttributeError,
    TypeError,
    ValueError,
    zlib.error,
)


@dataclass(frozen=True)
class FlateEncoding:
    data: bytes
    # PNG predictor ile yazıldıysa (bileşen sayısı, sütun sayısı).
    png_layout: tuple[int, int] | None = None


# Kaynaktaki nesne numarasına göre sonuç; None "olduğu gibi kalsın".
FlateCache = dict[tuple[int, int], FlateEncoding | None]


def recompress_streams(
    pdf: pikepdf.Pdf,
    cache: FlateCache,
    token: CancellationToken,
    progress: Callable[[float], None] | None = None,
    skipped: Collection[tuple[int, int]] = (),
) -> None:
    """Yalnızca küçülen akış yazılır; çözülen baytlar değişmez. `cache`
    aynı kaynağın sonraki denemelerinde hesabı yinelemeyi önler; bu yüzden
    verisi bu denemede değişen nesneler `skipped` ile dışarıda kalır."""
    streams = [
        item
        for item in pdf.objects
        if is_recompressible(item) and item.objgen not in skipped
    ]
    workers = worker_count()
    executor = ThreadPoolExecutor(workers)
    # (akış, açık boyut, ham boyut, hesap)
    pending: deque = deque()
    held = 0

    def finish_oldest() -> None:
        nonlocal held
        stream, size, raw_size, future = pending.popleft()
        held -= size
        encoding = cache[stream.objgen] = _smaller(future.result(), raw_size)
        _write(stream, encoding)

    try:
        for index, stream in enumerate(streams):
            token.raise_if_cancelled()

            if progress is not None:
                progress(index / len(streams))

            if stream.objgen in cache:
                _write(stream, cache[stream.objgen])
                continue

            # pikepdf nesnelerine yalnızca bu iş parçacığından erişilir.
            prepared = _prepare(stream)

            if prepared is None:
                cache[stream.objgen] = None
                continue

            data, layout, raw_size = prepared

            # Bellekte bekleyen açık veri sınırlıdır.
            while pending and (
                held + len(data) > MAX_DECODED_BYTES
                or len(pending) >= workers * 2
            ):
                finish_oldest()

            held += len(data)
            pending.append(
                (
                    stream,
                    len(data),
                    raw_size,
                    executor.submit(_encode, data, layout),
                )
            )
            del data, prepared

        while pending:
            token.raise_if_cancelled()
            finish_oldest()
    finally:
        executor.shutdown(cancel_futures=True)


def worker_count() -> int:
    return min(_MAX_WORKERS, os.cpu_count() or 1)


def estimate_saving(
    streams: list,
    token: CancellationToken,
) -> int:
    """Küçük örneklerden beklenen kayıpsız kazanç (bayt). Bütçeye
    sığmayan akışlar örneklenenlerin oranıyla hesaplanır."""
    budget = _SAMPLE_BUDGET_BYTES
    skip_budget = MAX_DECODED_BYTES
    sampled = saved = unsampled = 0.0

    for stream in sorted(streams, key=_length, reverse=True):
        token.raise_if_cancelled()

        if budget <= 0 or skip_budget <= 0:
            unsampled += _length(stream)
            continue

        try:
            raw = stream.read_raw_bytes()
            ratio, used, skipped = _sample(stream, raw, skip_budget)
        except _STREAM_ERRORS as error:
            logger.warning("Akış örneklenemedi: %s", type(error).__name__)
            continue

        budget -= used
        skip_budget -= skipped
        sampled += len(raw)
        saved += len(raw) * ratio

    if sampled:
        saved += unsampled * saved / sampled

    return round(saved)


def _length(stream) -> int:
    length = stream.get("/Length", 0)

    return length if isinstance(length, int) and length > 0 else 0


def _sample(
    stream,
    raw: bytes,
    skip_budget: int,
) -> tuple[float, int, int]:
    """(kazanç oranı, örneklenen ve atlanan açık bayt)."""
    # Artık baytlı akışa dokunulmaz; en sık görülen artık satır sonudur.
    if raw.endswith((b"\r", b"\n")):
        return 0.0, 0, 0

    start = max(0, len(raw) // 2 - _SAMPLE_LEAD_BYTES)
    inflater = zlib.decompressobj()
    lead, skipped, history = raw[:start], 0, b""

    while lead and skipped < skip_budget:
        chunk = inflater.decompress(lead, _SKIP_CHUNK_BYTES)
        lead = inflater.unconsumed_tail
        skipped += len(chunk)
        history = (history + chunk[-_DEFLATE_WINDOW_BYTES:])[
            -_DEFLATE_WINDOW_BYTES:
        ]

    if lead:
        return 0.0, 0, skipped

    rest = raw[start:]
    data = inflater.decompress(rest, _SAMPLE_BYTES)
    # Aynı bölümün kaynakta ve burada kapladığı yer karşılaştırılır.
    consumed = len(rest) - len(inflater.unconsumed_tail)

    if not data or consumed <= 0:
        return 0.0, len(data), skipped

    ratio = max(0.0, 1 - _sample_size(stream, data, history) / consumed)

    return ratio, len(data), skipped


def _sample_size(
    stream,
    data: bytes,
    history: bytes,
) -> float:
    columns = _png_columns(stream)

    if columns is not None:
        components = _sample_components(stream.get("/ColorSpace"))
        row = columns * components
        whole = len(data) - len(data) % row

        if whole:
            encoding = _encode(data[:whole], (components, columns))
            return len(encoding.data) * len(data) / whole

    # Sözlük, akışın örnekten önceki kısmının yerini tutar.
    compressor = (
        zlib.compressobj(_FLATE_LEVEL, zdict=history)
        if history
        else zlib.compressobj(_FLATE_LEVEL)
    )

    return len(compressor.compress(data) + compressor.flush())


def _sample_components(color_space) -> int:
    if color_space == Name.DeviceCMYK:
        return 4

    if color_space == Name.DeviceGray or (
        isinstance(color_space, pikepdf.Array)
        and color_space[0] in (Name.Indexed, Name.Separation, Name.CalGray)
    ):
        return 1

    return 3


def is_recompressible(item) -> bool:
    try:
        return (
            isinstance(item, Stream)
            and single_item(item.get("/Filter")) == Name.FlateDecode
            and item.get("/Type") not in _SKIPPED_TYPES
            # /F: veri dış dosyadadır.
            and "/F" not in item
        )
    except _STREAM_ERRORS:
        return False


def _inflate(raw: bytes, limit: int) -> bytes | None:
    """Akış tam, artıksız ve sınır içindeyse açık hali; değilse None."""
    inflater = zlib.decompressobj()
    data = inflater.decompress(raw, limit + 1)

    if len(data) > limit or not inflater.eof or inflater.unused_data:
        return None

    return data


def _prepare(
    stream,
) -> tuple[bytes, tuple[int, int] | None, int] | None:
    """(açık veri, predictor denenecekse düzen, ham boyut)."""
    try:
        raw = stream.read_raw_bytes()
        data = _inflate(raw, MAX_DECODED_BYTES)

        if data is None:
            return None

        return data, _png_layout(stream, len(data)), len(raw)
    except _STREAM_ERRORS as error:
        logger.warning("Akış olduğu gibi bırakıldı: %s", type(error).__name__)
        return None


def _png_columns(stream) -> int | None:
    """Predictor denenebilecek 8 bit görselin genişliği."""
    if (
        stream.get("/Subtype") != Name.Image
        or stream.get("/BitsPerComponent") != 8
    ):
        return None

    parameters = single_item(stream.get("/DecodeParms"))

    if parameters is not None and parameters.get("/Predictor", 1) != 1:
        return None

    width = stream.get("/Width")

    if not isinstance(width, int) or not 0 < width <= _MAX_PNG_COLUMNS:
        return None

    return width


def _png_layout(
    stream,
    size: int,
) -> tuple[int, int] | None:
    """8 bit görselde (bileşen sayısı, genişlik)."""
    width, height = _png_columns(stream), stream.get("/Height")

    if width is None or not isinstance(height, int) or height <= 0:
        return None

    components, rest = divmod(size, width * height)

    if rest or components not in _PNG_MODES:
        return None

    return components, width


def _encode(
    data: bytes,
    layout: tuple[int, int] | None,
) -> FlateEncoding:
    encoding = FlateEncoding(zlib.compress(data, _FLATE_LEVEL))

    if layout is None:
        return encoding

    predicted = FlateEncoding(png_predictor_data(data, *layout), layout)

    return min(encoding, predicted, key=_stored_size)


def png_predictor_data(
    data: bytes,
    components: int,
    width: int,
) -> bytes:
    """PNG'nin IDAT verisi, PDF'in PNG predictor'lı Flate akışıyla aynıdır."""
    size = (width, len(data) // (width * components))
    buffer = BytesIO()

    with Image.frombytes(_PNG_MODES[components], size, data) as image:
        image.save(buffer, "PNG", compress_level=_FLATE_LEVEL)

    png = buffer.getbuffer()
    offset = _PNG_SIGNATURE_BYTES
    chunks = []

    while offset < len(png):
        length = int.from_bytes(png[offset : offset + 4], "big")

        if png[offset + 4 : offset + 8] == b"IDAT":
            chunks.append(png[offset + 8 : offset + 8 + length])

        # Uzunluk, tür, veri ve CRC.
        offset += length + 12

    return b"".join(chunks)


def _stored_size(encoding: FlateEncoding) -> int:
    overhead = 0 if encoding.png_layout is None else _PREDICTOR_DICTIONARY_BYTES

    return len(encoding.data) + overhead


def _smaller(
    encoding: FlateEncoding,
    raw_size: int,
) -> FlateEncoding | None:
    return encoding if _stored_size(encoding) < raw_size else None


def _write(
    stream,
    encoding: FlateEncoding | None,
) -> None:
    if encoding is None:
        return

    if encoding.png_layout is None:
        # Sözlük aynen kalır; yalnızca deflate katmanı yenilenir.
        stream.write(
            encoding.data,
            filter=stream.get("/Filter"),
            decode_parms=stream.get("/DecodeParms"),
        )
        return

    write_png_predicted(stream, encoding.data, *encoding.png_layout)


def write_png_predicted(
    stream,
    data: bytes,
    components: int,
    columns: int,
) -> None:
    stream.write(
        data,
        filter=Name.FlateDecode,
        decode_parms=Dictionary(
            Predictor=_PNG_PREDICTOR,
            Colors=components,
            BitsPerComponent=8,
            Columns=columns,
        ),
    )
