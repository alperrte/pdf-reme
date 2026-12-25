"""Görsellerin gri veya siyah-beyaz karşılıklarının üretilmesi."""

import zlib
from dataclasses import dataclass, field
from io import BytesIO

import numpy as np
import pikepdf
from pikepdf import Array, Dictionary, Name, Stream, String
from PIL import Image, JpegImagePlugin

from pdf_reme.application.color_mode import ColorMode
from pdf_reme.infrastructure.pdf.color.color_spaces import (
    UnsafeColorError,
    component_count,
    family,
    is_gray,
)
from pdf_reme.infrastructure.pdf.color.gray_probe import GrayProbe
from pdf_reme.infrastructure.pdf.color.ink_image import to_ink
from pdf_reme.infrastructure.pdf.enhancement.image_encoder import (
    encode_group4,
    encode_jpeg2000,
)
from pdf_reme.infrastructure.pdf.pdf_image_support import single_item
from pdf_reme.infrastructure.pdf.pdf_stream_optimizer import (
    png_predictor_data,
    write_png_predicted,
)

_MAX_PIXELS = 200_000_000
_MAX_PALETTE_BITS = 8
_FALLBACK_JPEG_QUALITY = 90
# Sıkıştırma aşaması veriyi ayrıca en iyi düzeyde yeniden kodlar.
_DEFLATE_LEVEL = 6
# İki renkli görselde bundan yakın tonlar ayrı renk sayılmaz.
_MIN_TONE_GAP = 0.1
_WHITE = 255
# Yeni verinin kendisinin belirlediği anahtarlar.
_REPLACED_KEYS = ("/Decode", "/DecodeParms", "/SMaskInData", "/Alternates")


@dataclass(frozen=True)
class GrayImage:
    """Görsele yazılacak yeni veri ve anahtarlar. `data` None ise yalnızca
    renk uzayı değişir. `encoding` boşsa veri PNG predictor'lı Flate'tir."""

    keys: dict[str, object] = field(default_factory=dict)
    data: bytes | None = None
    encoding: dict[str, object] = field(default_factory=dict)
    # Renk anahtarının yerini alan maske: 1 bit, gizli yer 1.
    hidden: tuple[int, int, bytes] | None = None


def gray_image(
    pdf: pikepdf.Pdf,
    image: Stream,
    probe: GrayProbe,
    mode: ColorMode,
    dpi: float | None,
) -> GrayImage | None:
    """Görsel zaten istenen renklerdeyse None."""
    space = image.get("/ColorSpace")
    is_ink = mode == ColorMode.BLACK_WHITE
    has_key = isinstance(image.get("/Mask"), Array)
    bits = int(image.get("/BitsPerComponent", _MAX_PALETTE_BITS))

    if image.get("/ImageMask", False):
        return None

    if (
        space is not None
        and is_gray(space)
        and (not is_ink or (bits == 1 and family(space) != "/Indexed"))
    ):
        return None

    if image.get("/SMaskInData", 0):
        raise UnsafeColorError("Saydamlık görselin içinde.")

    if is_ink and "/Matte" in image.get("/SMask", {}):
        raise UnsafeColorError("Renkler saydamlıkla çarpılmış.")

    if (
        space is not None
        and component_count(space) == 1
        and bits <= (1 if is_ink else _MAX_PALETTE_BITS)
        and _is_plain_samples(image)
    ):
        return _with_palette(pdf, image, probe, bits, is_ink)

    width, height = int(image.Width), int(image.Height)

    if width < 1 or height < 1 or width * height > _MAX_PIXELS:
        raise UnsafeColorError("Görsel boyutu desteklenmiyor.")

    gray, visible = probe.image(pdf, image, space)
    hidden = None if visible is None else (width, height, encode_group4(visible))

    if is_ink:
        if visible is not None:
            gray[~visible] = _WHITE
            dpi = None

        ink = to_ink(gray, dpi)
        data, encoding = _encode_ink(ink)

        return GrayImage(_dimensions(ink, 1), data, encoding, hidden)

    data, encoding = _encode_like(image, gray, has_key)

    return GrayImage(_dimensions(gray, 8), data, encoding, hidden)


def write_gray_image(pdf: pikepdf.Pdf, target: Stream, new: GrayImage) -> None:
    if new.data is not None:
        for key in _REPLACED_KEYS:
            if key in target:
                del target[key]

        if new.encoding:
            settings = new.encoding.get("/DecodeParms")
            target.write(
                new.data,
                filter=new.encoding["/Filter"],
                decode_parms=(
                    None if settings is None else Dictionary(settings)
                ),
            )
        else:
            write_png_predicted(target, new.data, 1, int(new.keys["/Width"]))

    for key, value in new.keys.items():
        target[key] = value

    if new.hidden is not None:
        width, height, data = new.hidden
        target["/Mask"] = pdf.make_stream(
            data,
            Type=Name.XObject,
            Subtype=Name.Image,
            ImageMask=True,
            Width=width,
            Height=height,
            BitsPerComponent=1,
            Filter=Name.CCITTFaxDecode,
            DecodeParms=Dictionary(K=-1, Columns=width, Rows=height),
        )


def _with_palette(
    pdf: pikepdf.Pdf,
    image: Stream,
    probe: GrayProbe,
    bits: int,
    is_ink: bool,
) -> GrayImage:
    """Tek bileşenli görselin verisi aynen kalır; kodların tonunu yeni
    palet verir."""
    space = image.ColorSpace
    last = 2**bits - 1
    is_indexed = family(space) == "/Indexed"
    default = [0, last] if is_indexed else [0, 1]
    low, high = (float(value) for value in image.get("/Decode", default))
    values = [low + code * (high - low) / last for code in range(last + 1)]

    if is_indexed:
        # Paletin dışındaki kod son rengi alır.
        values = [min(round(value), int(space[2])) for value in values]

    grays = probe.grays(pdf, space, [(value,) for value in values])
    tones = [grays[(value,)] for value in values]

    if is_ink:
        middle = sum(tones) / len(tones)

        if max(tones) - min(tones) < _MIN_TONE_GAP:
            middle = 0.5

        tones = [float(tone > middle) for tone in tones]

    table = bytes(round(min(1.0, max(0.0, tone)) * _WHITE) for tone in tones)
    keys: dict[str, object] = {
        "/ColorSpace": Array(
            [Name.Indexed, Name.DeviceGray, last, String(table)]
        )
    }

    if "/Decode" in image:
        keys["/Decode"] = Array([0, last])

    return GrayImage(keys)


def _is_plain_samples(image: Stream) -> bool:
    """Kodlar, renk uzayından bağımsız ve kayıpsız okunur."""
    return single_item(image.get("/Filter")) not in (
        Name.DCTDecode,
        Name.JPXDecode,
    ) and not isinstance(image.get("/Mask"), Array)


def _encode_like(
    image: Stream,
    gray: np.ndarray,
    has_key: bool,
) -> tuple[bytes, dict[str, object]]:
    """Kayıplı kaynak benzer kalitede kayıplı, diğerleri kayıpsız kalır."""
    codec = single_item(image.get("/Filter"))

    if codec == Name.DCTDecode and not has_key:
        return _jpeg(gray, _luma_table(image)), {"/Filter": Name.DCTDecode}

    if codec == Name.JPXDecode and not has_key:
        bits = 8 * len(image.read_raw_bytes()) / gray.size

        return encode_jpeg2000(gray, bits), {"/Filter": Name.JPXDecode}

    data = png_predictor_data(
        gray.tobytes(), 1, gray.shape[1], _DEFLATE_LEVEL
    )

    return data, {}


def _luma_table(image: Stream) -> list[int] | None:
    try:
        with JpegImagePlugin.JpegImageFile(
            BytesIO(image.read_raw_bytes())
        ) as source:
            return source.quantization.get(source.layer[0][3])
    except (OSError, SyntaxError, ValueError, IndexError):
        # Tablo yalnızca kaliteyi eşlemek içindir; pikseller zaten okundu.
        return None


def _jpeg(gray: np.ndarray, table: list[int] | None) -> bytes:
    buffer = BytesIO()
    quality = (
        {"quality": _FALLBACK_JPEG_QUALITY}
        if table is None
        else {"qtables": [table]}
    )
    Image.fromarray(gray).save(
        buffer, "JPEG", optimize=True, progressive=True, **quality
    )

    return buffer.getvalue()


def _dimensions(pixels: np.ndarray, bits: int) -> dict[str, object]:
    height, width = pixels.shape

    return {
        "/Width": width,
        "/Height": height,
        "/BitsPerComponent": bits,
        "/ColorSpace": Name.DeviceGray,
    }


def _encode_ink(ink: np.ndarray) -> tuple[bytes, dict[str, object]]:
    """Belge CCITT G4 ile, noktalarla verilen fotoğraf Flate ile küçülür."""
    height, width = ink.shape
    data = encode_group4(ink)
    flate = zlib.compress(np.packbits(~ink, axis=1).tobytes(), _DEFLATE_LEVEL)

    if len(flate) < len(data):
        return flate, {"/Filter": Name.FlateDecode}

    return data, {
        "/Filter": Name.CCITTFaxDecode,
        "/DecodeParms": {"/K": -1, "/Columns": width, "/Rows": height},
    }
