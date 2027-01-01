"""Belgedeki bir görselin verisi ve pikselleri.

Renk uzayı, maske ve süzgeçler PDFium'a bırakılır: görsel boş sayfaya piksel
piksel çizilir. Çizimin örnekleri aynen verdiği testlerle doğrulanır."""

import re
from collections.abc import Callable, Iterator, Mapping
from decimal import Decimal
from itertools import count
from math import ceil, hypot
from pathlib import Path
from tempfile import TemporaryDirectory

import pikepdf
from pikepdf import Array, Dictionary, Name, Object, Pdf, Stream
from PIL import Image
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage

from pdf_reme.application.editing.images import (
    UNIT_SQUARE,
    ExportLoss,
    ImageFormat,
    ImagePlacement,
    Picture,
)
from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Matrix
from pdf_reme.domain.document.occurrences import ImageOccurrence
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.text import Color
from pdf_reme.infrastructure.pdf.content.inline_images import FULL_NAMES
from pdf_reme.infrastructure.pdf.editing.image_block import color_command
from pdf_reme.infrastructure.pdf.editing.image_writer import (
    color_spaces,
    image_object,
)
from pdf_reme.infrastructure.pdf.editing.new_image import (
    MAX_IMAGE_PIXELS,
    PICTURE_SIDE,
    is_srgb,
)
from pdf_reme.infrastructure.pdf.editing.scope_writer import (
    ContentScope,
    dictionary,
)
from pdf_reme.infrastructure.pdf.editing.working_document import (
    WorkingDocument,
)
from pdf_reme.infrastructure.pdf.jpx_header import sample_bits
from pdf_reme.infrastructure.pdf.page_drawing import draw_page
from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

JPEG_SUFFIXES = frozenset({".jpg", ".jpeg"})
JPEG_2000_SUFFIX = ".jp2"
# Uzantıdan Pillow'un biçim adına.
WRITTEN_FORMATS = {
    ".png": "PNG",
    JPEG_2000_SUFFIX: "JPEG2000",
    **dict.fromkeys(JPEG_SUFFIXES, "JPEG"),
}
_JPEG_QUALITY = 95
# Tek seferde çizilen en çok piksel; büyük görsel şeritler halinde okunur.
_TILE_PIXELS = 16_000_000
# Tek seferde kopyalanan en çok piksel.
_COPIED_PIXELS = 1_000_000
# PDF sayfasının kenar sınırı, punto.
_MAX_PAGE_SIDE = 14_000
_SAMPLE = (16, 16)
_MASKS = ("/SMask", "/Mask", "/SMaskInData")
# Eğik sayılmayan en büyük sapma ve esnetilmiş sayılmayan oran farkı.
_STRAIGHT = 1e-4
_SAME_RATIO = 0.01
_FORMATS = {
    "/DCTDecode": ImageFormat.JPEG,
    "/DCT": ImageFormat.JPEG,
    "/JPXDecode": ImageFormat.JPEG_2000,
    "/JBIG2Decode": ImageFormat.JBIG2,
    "/CCITTFaxDecode": ImageFormat.FAX,
    "/CCF": ImageFormat.FAX,
}
_SHORT_SPACES = {
    "/G": Name.DeviceGray,
    "/RGB": Name.DeviceRGB,
    "/CMYK": Name.DeviceCMYK,
    "/I": Name.Indexed,
}
_SHORT_FILTERS = {
    "/AHx": Name.ASCIIHexDecode,
    "/A85": Name.ASCII85Decode,
    "/LZW": Name.LZWDecode,
    "/Fl": Name.FlateDecode,
    "/RL": Name.RunLengthDecode,
    "/CCF": Name.CCITTFaxDecode,
    "/DCT": Name.DCTDecode,
}
_DATA_MARK = re.compile(rb"(?<=[\s\])>])ID(?=\s)")
_PLAIN_SPACES = (
    Name.DeviceGray,
    Name.DeviceRGB,
    Name.CalGray,
    Name.CalRGB,
)
_FILE_SPACES = (None, Name.DeviceGray, Name.DeviceRGB)
_PLAIN_COMPONENTS = (1, 3)
_SRGB_COMPONENTS = 3
# Ekranın gri eğrisinden ayırt edilmeyen gama değerleri.
_SCREEN_GAMMA = 2.2
_SAME_GAMMA = 0.2
_WRITTEN_BITS = 8
_RGBA_BYTES = 4
# Ekran renklerine çevrilince değişmeyen renk uzayları.
_SCREEN_SPACES = (None, Name.DeviceGray, Name.DeviceRGB, Name.CalGray)
_JPEG_START = b"\xff\xd8"
_PROFILE_MARK = b"ICC_PROFILE\0"
_PROFILE_SECTION = b"\xff\xe2"
_PROFILE_PART_BYTES = 65_519
# Bölüm numarası bir bayttır.
_MAX_PROFILE_BYTES = 255 * _PROFILE_PART_BYTES
_READ_ERRORS = (
    pikepdf.PdfError,
    OSError,
    TypeError,
    ValueError,
    RuntimeError,
)


class DocumentImage:
    """Belgedeki görselin, sayfadan bağımsız verisi."""

    def __init__(
        self, stream: Stream, color: Color | None, *, is_inline: bool
    ) -> None:
        self.stream = stream
        # Şablon görselin boyandığı renk; biliniyorsa.
        self.color = color
        self.is_inline = is_inline
        self.width, self.height = (
            _side(stream, key) for key in ("/Width", "/Height")
        )

    @classmethod
    def read(
        cls,
        document: WorkingDocument,
        content: PageContent,
        image: ImageOccurrence,
    ) -> "DocumentImage":
        stream = image_object(document, image)
        is_inline = stream is None

        try:
            if is_inline:
                stream = _inline_stream(document, content, image)

            return cls(
                stream,
                image.color if isinstance(image.color, Color) else None,
                is_inline=is_inline,
            )
        except _READ_ERRORS as error:
            raise _unreadable() from error

    @property
    def format(self) -> ImageFormat:
        filters = _filters(self.stream)

        return _FORMATS.get(
            filters[-1] if filters else "", ImageFormat.BITMAP
        )

    @property
    def is_stencil(self) -> bool:
        return self.stream.get("/ImageMask") is True

    @property
    def has_transparency(self) -> bool:
        return (
            self.is_stencil
            or isinstance(self.stream.get("/SMask"), Stream)
            or self.stream.get("/Mask") is not None
            or bool(self.stream.get("/SMaskInData", 0))
        )

    def original_data(self) -> tuple[bytes, ImageFormat] | None:
        """Belgede başka bir dosyaymış gibi duran veri; yoksa None."""
        # Öbür renk uzaylarında dosya, belgedekinden farklı görünür: CMYK
        # değerlerini görüntüleyiciler ters okur. JPEG 2000'in rengi, belge
        # yenisini vermedikçe dosyanın kendisindedir; belgenin profili ise
        # ona eklenemez.
        if self.format is ImageFormat.JPEG_2000:
            is_same_color = self._has_file_colors
        else:
            is_same_color = self._has_plain_colors

        if (
            self.format not in (ImageFormat.JPEG, ImageFormat.JPEG_2000)
            or len(_filters(self.stream)) != 1
            or "/Decode" in self.stream
            or not is_same_color
        ):
            return None

        data = self.stream.read_raw_bytes()

        if self.format is ImageFormat.JPEG:
            data = _with_profile(data, self.stream)

        return data, self.format

    @property
    def losses(self) -> frozenset[ExportLoss]:
        """Piksellerden yazılan dosyanın koruyamadıkları."""
        losses = set()

        if not _is_screen_space(self.stream.get("/ColorSpace")):
            losses.add(ExportLoss.COLOR_SPACE)

        if self._sample_bits > _WRITTEN_BITS:
            losses.add(ExportLoss.BIT_DEPTH)

        return frozenset(losses)

    @property
    def _sample_bits(self) -> int:
        if self.format is ImageFormat.JPEG_2000:
            # Derinlik belgede yazsa da geçerli olan dosyanınkidir.
            return sample_bits(self.stream.read_raw_bytes())

        bits = self.stream.get("/BitsPerComponent")

        return bits if type(bits) is int else 0

    @property
    def _has_file_colors(self) -> bool:
        space = self.stream.get("/ColorSpace")

        return space in _FILE_SPACES or _is_srgb(space) or _is_gray(space)

    @property
    def _has_plain_colors(self) -> bool:
        space = self.stream.get("/ColorSpace")
        options = self.stream.get("/DecodeParms")

        if isinstance(options, Array) and len(options) == 1:
            options = options[0]

        if "/ColorTransform" in dictionary(options):
            return False

        if isinstance(space, Array) and len(space) == 2:
            return space[0] in _PLAIN_SPACES or (
                space[0] == Name.ICCBased
                and isinstance(space[1], Stream)
                and space[1].get("/N") in _PLAIN_COMPONENTS
            )

        return space in _PLAIN_SPACES

    def pixels(
        self, size: tuple[int, int], check_cancelled: Callable[[], None]
    ) -> Image.Image:
        """RGBA; `size` görselin kendi boyutuysa örneklerin aynısı."""
        if size[0] * size[1] > MAX_IMAGE_PIXELS:
            raise _unreadable()

        try:
            result = self._drawn(size, check_cancelled)
            is_decoded = self._is_decoded(result, check_cancelled)
        except _READ_ERRORS as error:
            raise _unreadable() from error

        if not is_decoded:
            raise _unreadable()

        return result

    @property
    def largest_size(self) -> tuple[int, int]:
        """Açılabilen en büyük boyut; çoğu görselde kendi boyutu."""
        pixels = self.width * self.height
        scale = min(1.0, (MAX_IMAGE_PIXELS / pixels) ** 0.5)

        return max(1, int(self.width * scale)), max(
            1, int(self.height * scale)
        )

    def _is_decoded(
        self, pixels: Image.Image, check_cancelled: Callable[[], None]
    ) -> bool:
        """PDFium çözemediği görseli hiç çizmez."""
        if self.is_stencil:
            return True

        if self.has_transparency:
            if pixels.getbbox():
                return True

            # Tamamen saydam mı, çözülememiş mi?
            pixels = self._drawn(_SAMPLE, check_cancelled, with_mask=False)

        return pixels.getchannel("A").getextrema() == (255, 255)

    def picture(self, check_cancelled: Callable[[], None]) -> Picture:
        scale = min(1.0, PICTURE_SIDE / max(self.width, self.height))
        size = tuple(
            max(1, round(side * scale)) for side in (self.width, self.height)
        )
        pixels = self.pixels(size, check_cancelled)

        return as_picture(pixels)

    def _drawn(
        self,
        size: tuple[int, int],
        check_cancelled: Callable[[], None],
        *,
        with_mask: bool = True,
    ) -> Image.Image:
        width, height = size
        rows = max(1, _TILE_PIXELS // width)
        tiles = [
            (top, min(height, top + rows)) for top in range(0, height, rows)
        ]
        scale = min(1.0, _MAX_PAGE_SIDE / max(size))
        row_bytes = width * _RGBA_BYTES
        samples = bytearray(row_bytes * height)
        target = memoryview(samples)

        with (
            TemporaryDirectory(
                prefix="pdf-reme-", ignore_cleanup_errors=True
            ) as folder,
            Pdf.new() as pdf,
        ):
            image = self._copied(pdf, with_mask)
            content = pdf.make_stream(
                b"%s %f 0 0 %f 0 0 cm /I Do"
                % (self._color(), width * scale, height * scale)
            )

            for top, bottom in tiles:
                page = pdf.add_blank_page().obj
                page.MediaBox = Array(
                    [
                        0,
                        (height - bottom) * scale,
                        width * scale,
                        (height - top) * scale,
                    ]
                )
                page.Resources = Dictionary(XObject=Dictionary(I=image))
                page.Contents = content

            path = Path(folder) / "image.pdf"
            pdf.save(path)

            with open_document(path) as document:
                for index, (top, bottom) in enumerate(tiles):
                    check_cancelled()
                    # `constBits` görseli yaşatmaz; adı bu yüzden tutulur.
                    tile = _rgba(
                        draw_page(document, index, QSize(width, bottom - top))
                    )
                    target[top * row_bytes : bottom * row_bytes] = (
                        tile.constBits()
                    )

        # Pikselleri kopyalamaz.
        return Image.frombuffer("RGBA", size, samples, "raw", "RGBA", 0, 1)

    def _copied(self, pdf: Pdf, with_mask: bool) -> Object:
        image = pdf.copy_foreign(self.stream)

        # Katman, görselin kendisi değil sayfadaki görünürlüğüdür.
        for key in ("/OC",) if with_mask else ("/OC", *_MASKS):
            if key in image:
                del image[key]

        return image

    def _color(self) -> bytes:
        return b"" if self.color is None else color_command(self.color)


def as_visible(image: Image.Image, placement: ImagePlacement) -> Image.Image:
    """Kırpılmış ve döndürülmüş hali. `placement`, görselin ekrandaki yerine
    göredir: y yukarı doğrudur."""
    crop = placement.crop or UNIT_SQUARE
    left, right = (
        round(value * image.width) for value in (crop.left, crop.right)
    )
    top, bottom = (
        round((1 - value) * image.height) for value in (crop.top, crop.bottom)
    )
    left, top = min(left, image.width - 1), min(top, image.height - 1)
    box = left, top, max(right, left + 1), max(bottom, top + 1)
    cropped = image if box == (0, 0, *image.size) else image.crop(box)
    width, height = cropped.size
    # Kırpılmış görselin birim vektörlerinin ekrandaki karşılıkları.
    axes = Matrix(
        crop.right - crop.left, 0, 0, crop.top - crop.bottom, 0, 0
    ) @ Matrix(*_linear(placement.matrix), 0, 0)
    across, up = hypot(axes.a, axes.b), hypot(axes.c, axes.d)
    ratio = across * height / (up * width)
    turned = _transposed(cropped, axes)

    if turned is not None and abs(ratio - 1) <= _SAME_RATIO:
        return turned

    return _transformed(cropped, axes)


def as_picture(image: Image.Image) -> Picture:
    # `tobytes` tamamı için bellekte iki kopya tutar; şeritler tutmaz.
    row_bytes = image.width * _RGBA_BYTES
    rows = max(1, _COPIED_PIXELS // image.width)
    samples = bytearray(row_bytes * image.height)

    for top in range(0, image.height, rows):
        bottom = min(image.height, top + rows)
        samples[top * row_bytes : bottom * row_bytes] = image.crop(
            (0, top, image.width, bottom)
        ).tobytes()

    return Picture(*image.size, samples)


def encode(image: Image.Image, suffix: str, target: Path) -> None:
    is_opaque = image.getchannel("A").getextrema() == (255, 255)

    if is_opaque:
        image = image.convert("RGB")

    if suffix in JPEG_SUFFIXES:
        # JPEG saydamlık taşımaz.
        if not is_opaque:
            page = Image.new("RGB", image.size, "white")
            page.paste(image, mask=image.getchannel("A"))
            image = page

        image.save(target, "JPEG", quality=_JPEG_QUALITY, subsampling=0)
    else:
        image.save(target, WRITTEN_FORMATS[suffix])


def _linear(matrix: Matrix) -> tuple[float, float, float, float]:
    return matrix.a, matrix.b, matrix.c, matrix.d


def _transposed(image: Image.Image, axes: Matrix) -> Image.Image | None:
    """Çeyrek dönüş ve aynalamada pikseller yalnızca yer değiştirir."""
    size = max(map(abs, _linear(axes)))
    a, b, c, d = (
        0 if abs(value) <= size * _STRAIGHT else (1 if value > 0 else -1)
        for value in _linear(axes)
    )
    methods = {
        (1, 0, 0, 1): None,
        (-1, 0, 0, 1): Image.Transpose.FLIP_LEFT_RIGHT,
        (1, 0, 0, -1): Image.Transpose.FLIP_TOP_BOTTOM,
        (-1, 0, 0, -1): Image.Transpose.ROTATE_180,
        (0, 1, -1, 0): Image.Transpose.ROTATE_90,
        (0, -1, 1, 0): Image.Transpose.ROTATE_270,
        (0, -1, -1, 0): Image.Transpose.TRANSPOSE,
        (0, 1, 1, 0): Image.Transpose.TRANSVERSE,
    }

    if (a, b, c, d) not in methods:
        return None

    method = methods[a, b, c, d]

    return image if method is None else image.transpose(method)


def _transformed(image: Image.Image, axes: Matrix) -> Image.Image:
    """Görsel, en sık örneklendiği yöndeki çözünürlüğüyle yeniden çizilir."""
    width, height = image.size
    density = max(
        width / hypot(axes.a, axes.b), height / hypot(axes.c, axes.d)
    )
    box = UNIT_SQUARE.transformed(axes).bounds
    spans = box.right - box.left, box.top - box.bottom
    density = min(
        density, (MAX_IMAGE_PIXELS / (spans[0] * spans[1])) ** 0.5
    )
    size = tuple(max(1, ceil(span * density)) for span in spans)
    # Çıktı pikselinden görselin pikseline; iki uzayda da y aşağıdır.
    inverse = (
        Matrix(1 / density, 0, 0, -1 / density, box.left, box.top)
        @ axes.inverse()
        @ Matrix(width, 0, 0, -height, 0, height)
    )

    # Saydam piksellerin rengi kenarlara karışmaz.
    return (
        image.convert("RGBa")
        .transform(
            size,
            Image.Transform.AFFINE,
            (
                inverse.a,
                inverse.c,
                inverse.e,
                inverse.b,
                inverse.d,
                inverse.f,
            ),
            Image.Resampling.BICUBIC,
        )
        .convert("RGBA")
    )


def _rgba(image: QImage) -> QImage:
    if image.isNull():
        raise ValueError("Görsel çizilemedi.")

    return image.convertToFormat(QImage.Format.Format_RGBA8888)


def _inline_stream(
    document: WorkingDocument, content: PageContent, image: ImageOccurrence
) -> Stream:
    """`BI … ID … EI` verisinin, sayfadakiyle aynı görünen görsel nesnesi."""
    scope = ContentScope(document, content, image.source.form_path)
    raw = b"\n".join(scope.source_bytes(image.source.span))
    spaces = color_spaces(document, content, image)
    entries, data = _inline_parts(raw)
    # Sayfaya bağlanmadıkça kaydedilmez.
    result = document.pdf.make_stream(data)
    result.Type, result.Subtype = Name.XObject, Name.Image

    for key, value in entries.items():
        name = FULL_NAMES.get(key, key)

        if name == "/ColorSpace":
            value = _full_names(value, _SHORT_SPACES)

            if isinstance(value, Name):
                value = spaces.get(str(value), value)
        elif name == "/Filter":
            value = _full_names(value, _SHORT_FILTERS)

        if name != "/Length":
            result[name] = value

    return result


def _inline_parts(raw: bytes) -> tuple[Dictionary, bytes]:
    for mark in _DATA_MARK.finditer(raw):
        try:
            entries = Object.parse(
                b"<<" + raw[len(b"BI") : mark.start()] + b">>"
            )
        except (pikepdf.PdfError, ValueError):
            # Dizgenin içindeki "ID".
            continue

        return entries, raw[mark.end() + 1 : raw.rindex(b"EI")]

    raise ValueError("Görselin verisi bulunamadı.")


def _full_names(value: Object, names: Mapping[str, Name]) -> Object:
    if isinstance(value, Name):
        return names.get(str(value), value)

    return Array([_full_names(item, names) for item in value]) if isinstance(
        value, Array
    ) else value


def _filters(stream: Stream) -> list[str]:
    value = stream.get("/Filter")

    if value is None:
        return []

    return [
        str(item) for item in (value if isinstance(value, Array) else [value])
    ]


def _side(stream: Stream, key: str) -> int:
    value = stream.get(key)

    if type(value) is not int or value < 1:
        raise _unreadable()

    return value


def _with_profile(data: bytes, stream: Stream) -> bytes:
    """Renk profili PDF'te görselin yanındadır; dosyada içinde olmalıdır."""
    profile = _profile_of(stream)

    if (
        profile is None
        or len(profile) > _MAX_PROFILE_BYTES
        or _PROFILE_MARK in data
        or not data.startswith(_JPEG_START)
    ):
        return data

    return b"".join(
        (
            _JPEG_START,
            *_profile_sections(profile),
            data[len(_JPEG_START) :],
        )
    )


def _is_screen_space(space: Object | None) -> bool:
    if isinstance(space, Array) and len(space):
        if space[0] == Name.Indexed:
            return _is_screen_space(space[1])

        return space[0] in _SCREEN_SPACES or _is_srgb(space)

    return space in _SCREEN_SPACES


def _is_srgb(space: Object | None) -> bool:
    profile = _profile_in(space)

    return (
        profile is not None
        and space[1].get("/N") == _SRGB_COMPONENTS
        and is_srgb(profile)
    )


def _is_gray(space: Object | None) -> bool:
    """Dosyadaki grinin ekranda göründüğü gibi görünen ayarlı gri."""
    if (
        not isinstance(space, Array)
        or len(space) != 2
        or space[0] != Name.CalGray
    ):
        return False

    gamma = dictionary(space[1]).get("/Gamma", 1)

    return (
        isinstance(gamma, (int, float, Decimal))
        and abs(float(gamma) - _SCREEN_GAMMA) <= _SAME_GAMMA
    )


def _profile_of(stream: Stream) -> bytes | None:
    return _profile_in(stream.get("/ColorSpace"))


def _profile_in(space: Object | None) -> bytes | None:
    if (
        not isinstance(space, Array)
        or len(space) != 2
        or space[0] != Name.ICCBased
        or not isinstance(space[1], Stream)
    ):
        return None

    try:
        return space[1].read_bytes()
    except _READ_ERRORS:
        return None


def _profile_sections(profile: bytes) -> Iterator[bytes]:
    parts = [
        profile[start : start + _PROFILE_PART_BYTES]
        for start in range(0, len(profile), _PROFILE_PART_BYTES)
    ]

    for number, part in zip(count(1), parts, strict=False):
        body = _PROFILE_MARK + bytes((number, len(parts))) + part
        yield _PROFILE_SECTION + (len(body) + 2).to_bytes(2, "big") + body


def _unreadable() -> EditRefusedError:
    return EditRefusedError(EditabilityReason.UNREADABLE_IMAGE)
