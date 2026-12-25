"""Sıkıştırma adayının kaynakla yapısal eşliğini denetler."""

import zlib
from collections.abc import Collection
from enum import Enum
from io import BytesIO
from pathlib import Path

import pikepdf
from pikepdf import Array, Dictionary, Name, Stream
from PIL import Image, ImageChops, JpegImagePlugin

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.application.pdf_analysis import ImageEncoding
from pdf_reme.infrastructure.pdf.pdf_image_support import (
    base_color_space,
    inspect_image,
    single_item,
)
from pdf_reme.infrastructure.pdf.pdf_page_renderer import (
    MAX_PAGE_PIXELS,
    MIN_RASTER_DPI,
    PAGE_SIZE_TOLERANCE_POINTS,
    POINTS_PER_INCH,
    open_drawable_source,
    raster_page_content,
    render_page,
    render_size,
    visible_page_size,
)
from pdf_reme.infrastructure.pdf.syntax_check import (
    has_new_syntax_problems,
)


class _Structure(str, Enum):
    BOOKMARK = "yer imi"
    FORM = "form"
    ANNOTATION = "annotation/bağlantı"
    FONT = "font"
    CONTENT = "içerik"
    PAGE = "sayfa"
    METADATA = "metadata"
    IMAGE = "görsel"
    OTHER = "diğer"


_KEY_STRUCTURES = {
    "/Outlines": _Structure.BOOKMARK,
    "/AcroForm": _Structure.FORM,
    "/Annots": _Structure.ANNOTATION,
    "/Font": _Structure.FONT,
    "/Pages": _Structure.PAGE,
    "/Metadata": _Structure.METADATA,
}
_TYPE_STRUCTURES = (
    (Name.Page, _Structure.PAGE),
    (Name.Pages, _Structure.PAGE),
    (Name.Font, _Structure.FONT),
    (Name.Annot, _Structure.ANNOTATION),
    (Name.Metadata, _Structure.METADATA),
)
_INHERITABLE_PAGE_KEYS = ("/MediaBox", "/CropBox", "/Rotate", "/UserUnit")
# Akış yeniden kodlandığında değişebilen anahtarlar.
_ENCODING_KEYS = frozenset({"/Filter", "/DecodeParms"})
# Yeniden kodlanan görselde ayrıca denetlenip değişebilen anahtarlar.
_IMAGE_KEYS = frozenset(
    {"/Width", "/Height", "/BitsPerComponent", "/ColorSpace"}
)
# Renk dönüşümünde değişen girdiler. Küçük resim (/Thumb) silinir.
_PAGE_COLOR_KEYS = frozenset({"/Contents", "/Resources", "/Group", "/Thumb"})
_FIELD_COLOR_KEYS = frozenset({"/DA"})
_ANNOTATION_COLOR_KEYS = _FIELD_COLOR_KEYS | {"/AP", "/C", "/IC", "/MK"}
_STRUCTURE_CONTENT_KEYS = ("/Stm", "/Obj")
_INFLATE_CHUNK_BYTES = 1024 * 1024
# qpdf, Root /Extensions altındaki Adobe girdisini kayıtta yeniden yazar.
_REWRITTEN_EXTENSION = "/ADBE"

# Raster karşılaştırması: düşük çözünürlüklü gri görüntüde en farklı blok.
# Gerçek belgelerde doğru adayda en çok 16, komşu sayfayla en az 28.
RASTER_COMPARE_DPI = 12
RASTER_COMPARE_BLOCK = 4
MAX_RASTER_BLOCK_DIFFERENCE = 24
# Raster çıktıda bunların dışında anahtar (eylem, ek dosya, form) olamaz.
_RASTER_ROOT_KEYS = frozenset({"/Type", "/Pages", "/Metadata"})
_RASTER_PAGE_KEYS = frozenset(
    {"/Type", "/Parent", "/MediaBox", "/Resources", "/Contents", "/UserUnit"}
)
_RASTER_COLOR_SPACES = {"L": Name.DeviceGray, "RGB": Name.DeviceRGB}


class PdfOutputValidator:
    def validate_structure(
        self,
        source: Path,
        candidate: Path,
        changed_image_ids: Collection[tuple[int, int]],
        cancellation: CancellationToken | None = None,
    ) -> None:
        """Aday kaynaktan farklıysa CompressionError yükseltir.
        Yalnızca `changed_image_ids` görsellerinin verisi değişebilir."""
        token = cancellation or CancellationToken()

        try:
            with (
                pikepdf.open(source) as original,
                pikepdf.open(candidate) as output,
            ):
                if output.is_encrypted:
                    raise self._invalid("Sıkıştırılmış PDF şifreli.")

                self._compare_documents(
                    original,
                    output,
                    changed_image_ids,
                    token,
                )

            token.raise_if_cancelled()

            if has_new_syntax_problems(
                source,
                candidate,
                token,
                changed_data_is_checked=True,
            ):
                raise self._invalid(
                    "Sıkıştırılmış PDF sözdizimi denetiminden geçemedi."
                )

        except (
            pikepdf.PdfError,
            pikepdf.PasswordError,
            AttributeError,
            TypeError,
            ValueError,
        ) as error:
            raise self._invalid(
                "Sıkıştırılmış PDF doğrulanamadı."
            ) from error

    def validate_recolored(
        self,
        source: Path,
        candidate: Path,
        cancellation: CancellationToken | None = None,
    ) -> None:
        """Rengi çevrilen belgede renk taşıyan girdiler dışında her şey
        kaynaktakiyle aynı olmalı. Sayfaların görünüşünü `color_check`
        karşılaştırır."""
        token = cancellation or CancellationToken()

        try:
            with (
                pikepdf.open(source) as original,
                pikepdf.open(candidate) as output,
            ):
                self._compare_documents(
                    original,
                    output,
                    frozenset(),
                    token,
                    recolored=True,
                )

            token.raise_if_cancelled()

            if has_new_syntax_problems(source, candidate, token):
                raise self._invalid(
                    "Rengi çevrilen PDF sözdizimi denetiminden geçemedi."
                )

        except (
            pikepdf.PdfError,
            AttributeError,
            TypeError,
            ValueError,
        ) as error:
            raise self._invalid(
                "Rengi çevrilen PDF doğrulanamadı."
            ) from error

    def validate_raster(
        self,
        source: Path,
        candidate: Path,
        cancellation: CancellationToken | None = None,
    ) -> None:
        """Her aday sayfası, kaynağın aynı sıradaki sayfasını gösteren tek
        bir görselden ibaret değilse CompressionError yükseltir."""
        token = cancellation or CancellationToken()

        try:
            with (
                open_drawable_source(source) as (original, document),
                pikepdf.open(candidate) as output,
            ):
                if output.is_encrypted:
                    raise self._invalid("Sıkıştırılmış PDF şifreli.")

                if set(output.Root.keys()) - _RASTER_ROOT_KEYS:
                    raise self._mismatch(_Structure.OTHER)

                if len(original.pages) != len(output.pages):
                    raise self._mismatch(_Structure.PAGE)

                for index, (page, shown) in enumerate(
                    zip(original.pages, output.pages)
                ):
                    token.raise_if_cancelled()
                    size = visible_page_size(page)
                    self._check_raster_layout(shown, size)
                    self._check_raster_image(
                        shown.obj.Resources.XObject.Im0,
                        size,
                        document,
                        index,
                    )

        except (
            pikepdf.PdfError,
            pikepdf.PasswordError,
            ArithmeticError,
            AttributeError,
            TypeError,
            ValueError,
        ) as error:
            raise self._invalid(
                "Sıkıştırılmış PDF doğrulanamadı."
            ) from error

    def _check_raster_layout(
        self,
        page: pikepdf.Page,
        source_size: tuple[float, float],
    ) -> None:
        if set(page.obj.keys()) - _RASTER_PAGE_KEYS or any(
            abs(a - b) > PAGE_SIZE_TOLERANCE_POINTS
            for a, b in zip(source_size, visible_page_size(page))
        ):
            raise self._mismatch(_Structure.PAGE)

        left, bottom, width, height = (float(v) for v in page.obj.MediaBox)
        resources = page.obj.Resources

        if not (
            left == bottom == 0
            and set(resources.keys()) == {"/XObject"}
            and set(resources.XObject.keys()) == {"/Im0"}
            and page.obj.Contents.read_bytes()
            == raster_page_content(width, height)
        ):
            raise self._mismatch(_Structure.CONTENT)

    def _check_raster_image(
        self,
        image,
        page_size: tuple[float, float],
        document,
        index: int,
    ) -> None:
        """Görsel tam çözülmeli ve kaynak sayfanın çizimine benzemeli."""
        width, height = int(image.Width), int(image.Height)
        smallest = render_size(*page_size, MIN_RASTER_DPI)

        if not (
            image.Filter == Name.DCTDecode
            and smallest[0] <= width
            and smallest[1] <= height
            and width * height <= MAX_PAGE_PIXELS
        ):
            raise self._mismatch(_Structure.IMAGE)

        try:
            with Image.open(
                BytesIO(image.read_raw_bytes()),
                formats=["JPEG"],
            ) as decoded:
                if decoded.size != (width, height) or image.ColorSpace != (
                    _RASTER_COLOR_SPACES.get(decoded.mode)
                ):
                    raise self._mismatch(_Structure.IMAGE)

                shown = decoded.convert("L")
        except (OSError, Image.DecompressionBombError) as error:
            raise self._mismatch(_Structure.IMAGE) from error

        drawn = render_page(document, index, (width, height)).convert("L")
        compared = tuple(
            max(1, round(value * RASTER_COMPARE_DPI / POINTS_PER_INCH))
            for value in page_size
        )
        difference = ImageChops.difference(
            drawn.resize(compared, Image.Resampling.BOX),
            shown.resize(compared, Image.Resampling.BOX),
        )

        if (
            difference.reduce(RASTER_COMPARE_BLOCK).getextrema()[1]
            > MAX_RASTER_BLOCK_DIFFERENCE
        ):
            raise self._mismatch(_Structure.PAGE)

    def _compare_documents(
        self,
        original: pikepdf.Pdf,
        output: pikepdf.Pdf,
        changed_image_ids: Collection[tuple[int, int]],
        token: CancellationToken,
        recolored: bool = False,
    ) -> None:
        """İki nesne grafiğini birlikte, özyinelemesiz dolaşır."""
        page_pairs = self._page_pairs(original, output)
        root = original.Root
        # qpdf nesneleri yeniden numaralar; eşlik bu tabloyla izlenir.
        counterparts = {root.objgen: output.Root.objgen}
        counterparts.update(
            (source.objgen, candidate.objgen)
            for source, candidate, _ in page_pairs
        )
        visited = {root.objgen}
        # Yığının sonu önce işlenir: sayfalar başka yollardan
        # ulaşılmadan kendi türleriyle karşılaştırılsın.
        pending = [
            *self._root_pairs(root, output.Root),
            (
                original.trailer.get("/Info"),
                output.trailer.get("/Info"),
                _Structure.METADATA,
            ),
            *reversed(page_pairs),
        ]

        while pending:
            token.raise_if_cancelled()
            source, candidate, structure = pending.pop()

            if self._is_indirect(source) or self._is_indirect(candidate):
                if not (
                    self._is_indirect(source)
                    and self._is_indirect(candidate)
                    and counterparts.setdefault(
                        source.objgen,
                        candidate.objgen,
                    )
                    == candidate.objgen
                ):
                    if isinstance(source, Stream):
                        structure = self._structure_of(source, structure)

                    raise self._mismatch(structure)

                if source.objgen in visited:
                    continue

                visited.add(source.objgen)

            pending.extend(
                self._compare_values(
                    source,
                    candidate,
                    structure,
                    changed_image_ids,
                    recolored,
                )
            )

    def _page_pairs(
        self,
        original: pikepdf.Pdf,
        output: pikepdf.Pdf,
    ) -> list[tuple]:
        if len(original.pages) != len(output.pages):
            raise self._mismatch(_Structure.PAGE)

        pairs = []

        for source, candidate in zip(original.pages, output.pages):
            for key in _INHERITABLE_PAGE_KEYS:
                if self._inherited(source.obj, key) != self._inherited(
                    candidate.obj,
                    key,
                ):
                    raise self._mismatch(_Structure.PAGE)

            pairs.append((source.obj, candidate.obj, _Structure.PAGE))

        return pairs

    def _inherited(
        self,
        node,
        key: str,
    ):
        seen = set()

        while isinstance(node, Dictionary) and node.objgen not in seen:
            if key in node:
                value = node[key]

                return list(value) if isinstance(value, Array) else value

            if node.is_indirect:
                seen.add(node.objgen)

            node = node.get("/Parent")

        return None

    def _root_pairs(
        self,
        source,
        candidate,
    ) -> list[tuple]:
        ignored = frozenset({"/Extensions"})
        pairs = self._entry_pairs(
            source,
            candidate,
            _Structure.OTHER,
            ignored,
        )
        source_extensions = self._preserved_extensions(source)
        candidate_extensions = self._preserved_extensions(candidate)

        if source_extensions.keys() != candidate_extensions.keys():
            raise self._mismatch(_Structure.OTHER)

        return pairs + [
            (value, candidate_extensions[key], _Structure.OTHER)
            for key, value in source_extensions.items()
        ]

    def _preserved_extensions(
        self,
        root,
    ) -> dict:
        extensions = root.get("/Extensions")

        if not isinstance(extensions, Dictionary):
            return {}

        return {
            key: extensions[key]
            for key in extensions
            if key != _REWRITTEN_EXTENSION
        }

    def _compare_values(
        self,
        source,
        candidate,
        structure: _Structure,
        changed_image_ids: Collection[tuple[int, int]],
        recolored: bool,
    ) -> list[tuple]:
        """İki değeri karşılaştırır; sırada bekleyecek alt çiftleri döner."""
        if isinstance(source, Stream):
            if not isinstance(candidate, Stream):
                raise self._mismatch(structure)

            return self._stream_pairs(
                source,
                candidate,
                self._structure_of(source, structure),
                changed_image_ids,
            )

        if isinstance(source, Dictionary):
            if not isinstance(candidate, Dictionary):
                raise self._mismatch(structure)

            ignored = self._equal_media_box(source, candidate)

            if recolored:
                ignored |= self._color_keys(source)

            return self._entry_pairs(
                source,
                candidate,
                self._structure_of(source, structure),
                ignored,
            )

        if isinstance(source, Array):
            if not (
                isinstance(candidate, Array)
                and len(source) == len(candidate)
            ):
                raise self._mismatch(structure)

            return [
                (value, other, structure)
                for value, other in zip(source, candidate)
            ]

        # Skalerlerde tür de eşit olmalı: 1, 1.0 ve true farklıdır.
        if not (
            self._kind(source) == self._kind(candidate)
            and source == candidate
        ):
            raise self._mismatch(structure)

        return []

    def _color_keys(self, source) -> frozenset[str]:
        """Renk dönüşümünün değiştirebildiği girdiler."""
        if source.get("/Type") in (Name.Page, Name.Pages):
            return _PAGE_COLOR_KEYS

        if "/Rect" in source:
            return _ANNOTATION_COLOR_KEYS

        # Yapı ağacı, içeriği taşıyan formun yeni hâlini gösterir.
        return _FIELD_COLOR_KEYS | {
            key
            for key in _STRUCTURE_CONTENT_KEYS
            if isinstance(source.get(key), Stream)
        }

    def _equal_media_box(
        self,
        source,
        candidate,
    ) -> frozenset[str]:
        """qpdf kutusu olmayan sayfaya varsayılan /MediaBox ekler; bellekteki
        ondalık değerler dosyaya tam sayı yazılır. Sayısal eşitlik yeter."""
        key = "/MediaBox"

        if not (
            source.get("/Type") == Name.Page
            and key in source
            and key in candidate
        ):
            return frozenset()

        box, other = source[key], candidate[key]

        if (
            isinstance(box, Array)
            and isinstance(other, Array)
            and list(box) == list(other)
        ):
            return frozenset({key})

        return frozenset()

    def _stream_pairs(
        self,
        source,
        candidate,
        structure: _Structure,
        changed_image_ids: Collection[tuple[int, int]],
    ) -> list[tuple]:
        ignored = {"/Length"}

        if source.objgen in changed_image_ids:
            self._check_reencoded_image(source, candidate)
            ignored |= _ENCODING_KEYS | _IMAGE_KEYS
            color_space = base_color_space(source)

            if color_space != source.ColorSpace:
                # Paleti çözülen görselde palete ait /Decode kalamaz.
                if "/Decode" in candidate:
                    raise self._mismatch(structure)

                ignored.add("/Decode")

            return [
                (color_space, candidate.ColorSpace, structure),
                *self._entry_pairs(source, candidate, structure, ignored),
            ]

        if not (
            source.get("/Filter") == candidate.get("/Filter")
            and source.read_raw_bytes() == candidate.read_raw_bytes()
        ):
            # Flate akışı yeniden sıkıştırılmış olabilir; qpdf da
            # sıkıştırılmamış veya eski filtreli akışı Flate yapar.
            # Başka hiçbir filtrenin baytları değişemez.
            if source.get("/Filter") == candidate.get(
                "/Filter"
            ) and not self._is_flate(source):
                raise self._mismatch(structure)

            self._check_same_content(source, candidate, structure)
            ignored |= _ENCODING_KEYS

        return self._entry_pairs(source, candidate, structure, ignored)

    def _check_same_content(
        self,
        source,
        candidate,
        structure: _Structure,
    ) -> None:
        """Çözülen baytlar birebir aynı olmalı. Flate adayı ayrıca tam ve
        artıksız olmalı: qpdf kırpık akışı hata vermeden çözebilir."""
        expected = source.read_bytes()
        raw = candidate.read_raw_bytes()

        # qpdf boş içeriği sıfır baytlık Flate akışı olarak yazar.
        # Predictor'lı akış, açılınca en çok satır başına bir bayt uzar.
        if (
            self._is_flate(candidate)
            and (raw or expected)
            and not self._is_whole_flate(raw, 2 * len(expected) + 1)
        ):
            raise self._mismatch(structure)

        if candidate.read_bytes() != expected:
            raise self._mismatch(structure)

    def _is_flate(self, stream) -> bool:
        return single_item(stream.get("/Filter")) == Name.FlateDecode

    def _is_whole_flate(
        self,
        raw: bytes,
        limit: int,
    ) -> bool:
        """Belleği sabit tutarak açar; `limit` aşılırsa da False."""
        inflater = zlib.decompressobj()
        size = 0

        try:
            while not inflater.eof:
                chunk = inflater.decompress(raw, _INFLATE_CHUNK_BYTES)
                raw = inflater.unconsumed_tail
                size += len(chunk)

                if size > limit or not (chunk or raw or inflater.eof):
                    return False
        except zlib.error:
            return False

        return not inflater.unused_data

    def _check_reencoded_image(
        self,
        source,
        candidate,
    ) -> None:
        data = candidate.read_raw_bytes()
        # Filtre, bileşen sayısı ve piksel boyutu sözlükle uyumlu mu?
        support = inspect_image(candidate, data)

        if (
            support.unsupported_reason is not None
            or candidate.Width > source.Width
            or candidate.Height > source.Height
        ):
            raise self._mismatch(_Structure.IMAGE)

        if support.encoding == ImageEncoding.SAMPLES:
            size = candidate.Width * candidate.Height * support.components

            if (
                not self._is_whole_flate(data, 2 * size)
                or len(candidate.read_bytes()) != size
            ):
                raise self._mismatch(_Structure.IMAGE)

            return

        try:
            with JpegImagePlugin.JpegImageFile(BytesIO(data)) as image:
                image.load()
        except (OSError, SyntaxError, ValueError) as error:
            raise self._mismatch(_Structure.IMAGE) from error

    def _entry_pairs(
        self,
        source,
        candidate,
        structure: _Structure,
        ignored: Collection[str] = frozenset(),
    ) -> list[tuple]:
        # keys() null değerli girdileri vermez. UTF-8 olmayan adlarda
        # items() ve get() hata verdiği için [] kullanılır.
        keys = set(source.keys()) - set(ignored)
        different = keys ^ (set(candidate.keys()) - set(ignored))

        if different:
            raise self._mismatch(
                self._child_structure(structure, min(different))
            )

        return [
            (
                source[key],
                candidate[key],
                self._child_structure(structure, key),
            )
            for key in sorted(keys)
        ]

    def _structure_of(
        self,
        value,
        inherited: _Structure,
    ) -> _Structure:
        """Nesne türünü kendisi söylüyorsa o, yoksa yoldan gelen."""
        subtype = value.get("/Subtype")

        if isinstance(value, Stream):
            if subtype == Name.Image:
                return _Structure.IMAGE

            if subtype == Name.Form:
                return _Structure.CONTENT

        if "/FT" in value:
            return _Structure.FORM

        object_type = value.get("/Type")

        return next(
            (
                structure
                for name, structure in _TYPE_STRUCTURES
                if object_type == name
            ),
            inherited,
        )

    def _child_structure(
        self,
        parent: _Structure,
        key: str,
    ) -> _Structure:
        # /Contents yalnızca sayfada içeriktir; annotation'da metindir.
        if key == "/Contents" and parent == _Structure.PAGE:
            return _Structure.CONTENT

        return _KEY_STRUCTURES.get(key, parent)

    def _is_indirect(
        self,
        value,
    ) -> bool:
        return isinstance(value, pikepdf.Object) and value.is_indirect

    def _kind(
        self,
        value,
    ):
        if isinstance(value, pikepdf.Object):
            return value._type_code

        return type(value)

    def _mismatch(
        self,
        structure: _Structure,
    ) -> CompressionError:
        return self._invalid(
            "Sıkıştırılmış PDF doğrulanamadı: "
            f"{structure.value} yapısı korunamadı."
        )

    def _invalid(
        self,
        message: str,
    ) -> CompressionError:
        return CompressionError(
            CompressionErrorReason.OUTPUT_INVALID,
            message,
        )
