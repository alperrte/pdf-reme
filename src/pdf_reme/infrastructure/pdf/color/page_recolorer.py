"""Tek sayfanın içeriğinin, kaynaklarının ve annotation'larının griye veya
siyah-beyaza çevrilmesi. Kaynak nesneler değişmez, kopyaları üretilir."""

import re
import zlib
from collections.abc import Callable
from dataclasses import dataclass

import pikepdf
from pikepdf import Array, Dictionary, Name, Page, Stream, String

from pdf_reme.application.color_mode import ColorMode
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.infrastructure.pdf.color.color_spaces import (
    UnsafeColorError,
)
from pdf_reme.infrastructure.pdf.color.content_colors import (
    GRAY_PATTERN_NAME,
    InlineImageError,
    black_or_white,
    decode_name,
    recolor_content,
)
from pdf_reme.infrastructure.pdf.color.gray_functions import gray_shading
from pdf_reme.infrastructure.pdf.color.gray_images import (
    GrayImage,
    gray_image,
    write_gray_image,
)
from pdf_reme.infrastructure.pdf.color.gray_probe import GrayProbe
from pdf_reme.infrastructure.pdf.enhancement.page_content import (
    copy_stream,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import PdfImageUsage
from pdf_reme.infrastructure.pdf.pdf_page_renderer import POINTS_PER_INCH

ObjectId = tuple[int, int]
_Entries = dict[str, object]

_MAX_DEPTH = 20
_DEVICE_SPACES = {
    "DeviceGray": Name.DeviceGray,
    "DeviceRGB": Name.DeviceRGB,
    "DeviceCMYK": Name.DeviceCMYK,
    "Pattern": Name.Pattern,
}
_SPACE_OF_COUNT = {3: Name.DeviceRGB, 4: Name.DeviceCMYK}
_USED_NAMES = re.compile(rb"/([^\x00\s()<>\[\]{}/%]+)")
_TILING = 1
_UNCOLORED = 2
_APPEARANCES = ("/N", "/R", "/D")
# Verinin kendisine ait anahtarlar ve çizim uygulamasının, eski renkleri
# saklayan özel verisi.
_DROPPED_FORM_KEYS = ("/Length", "/Filter", "/DecodeParms", "/PieceInfo")
# Yapı ağacının, form ve görselleri gösteren anahtarları.
_STRUCTURE_TARGETS = ("/Stm", "/Obj")
# Yalnızca bu alt sözlüklerdeki nesneler dönüştürülür.
_CONVERTED_RESOURCES = ("/XObject", "/Pattern", "/Shading", "/Font")


@dataclass(frozen=True)
class _Drawing:
    """İçerik ile onun kullandığı kaynakların yeni hâli."""

    data: bytes
    resources: Dictionary
    is_changed: bool


class PageRecolorer:
    """Aynı açık belgenin sayfaları için kullanılır. Sayfalar arasında
    paylaşılan nesne bir kez dönüştürülür."""

    def __init__(
        self,
        pdf: pikepdf.Pdf,
        probe: GrayProbe,
        images: dict[object, GrayImage | None | UnsafeColorError],
        usage: PdfImageUsage | None,
        token: CancellationToken,
    ) -> None:
        self._pdf = pdf
        self._probe = probe
        # Kaynağın her açılışında aynı kalan nesne numaralarıyla saklanır.
        self._images = images
        self._source_objects = len(pdf.objects)
        self._usage = usage
        self._token = token
        self._known: dict[object, object] = {}
        # Kaynaktaki nesne → onun yerine çizilen yeni nesne.
        self._replaced: dict[ObjectId, object] = {}
        self._open: set[object] = set()

    def recolor(self, page: Page, mode: ColorMode) -> bool:
        """Sayfada değişecek renk yoksa False. UnsafeColorError verirse
        sayfaya dokunmamıştır."""
        self._open.clear()

        try:
            changes = self._annotation_changes(page, mode)
            drawing = self._draw(
                _page_content(page), page.resources, mode, False, 0
            )
            entries = self._page_entries(page, drawing, mode)
        except (
            pikepdf.PdfError,
            ArithmeticError,
            AttributeError,
            IndexError,
            KeyError,
            MemoryError,
            TypeError,
            ValueError,
        ) as error:
            raise UnsafeColorError("Sayfa okunamadı.") from error

        if drawing.is_changed:
            changes.append((page.obj, entries))

            # Renkli küçük resim eskidi; görüntüleyiciler yenisini üretir.
            if "/Thumb" in page.obj:
                del page.obj["/Thumb"]

        for owner, values in changes:
            for key, value in values.items():
                owner[key] = value

        return bool(changes)

    def update_structure(self) -> None:
        """Erişilebilirlik ağacı yeni nesneleri göstersin; eskileri dosyada
        kalmasın."""
        if not self._replaced or "/StructTreeRoot" not in self._pdf.Root:
            return

        for element in self._pdf.objects:
            if not isinstance(element, Dictionary):
                continue

            kids = element.get("/K")

            for item in (
                element,
                *(kids if isinstance(kids, Array) else [kids]),
            ):
                if not isinstance(item, Dictionary):
                    continue

                for key in _STRUCTURE_TARGETS:
                    target = item.get(key)

                    if (
                        isinstance(target, Stream)
                        and target.objgen in self._replaced
                    ):
                        item[key] = self._replaced[target.objgen]

    def _page_entries(
        self,
        page: Page,
        drawing: _Drawing,
        mode: ColorMode,
    ) -> _Entries:
        if not drawing.is_changed:
            return {}

        entries: _Entries = {
            "/Contents": self._content_stream(drawing.data),
            "/Resources": drawing.resources,
        }
        group = _gray_group(page.obj)

        if group is not None:
            entries["/Group"] = group

        return entries

    def _draw(
        self,
        data: bytes,
        resources,
        mode: ColorMode,
        inherits_color: bool,
        depth: int,
    ) -> _Drawing:
        self._token.raise_if_cancelled()

        if depth > _MAX_DEPTH:
            raise UnsafeColorError("İçerik çok derin iç içe geçmiş.")

        def recolored():
            return recolor_content(
                data,
                lambda name: _space_named(resources, name),
                lambda space, colors: self._probe.grays(
                    self._pdf, space, colors
                ),
                mode,
                inherits_color,
            )

        try:
            content = recolored()
        except InlineImageError:
            data, resources = self._externalized(data, resources)
            content = recolored()

        new, is_changed = self._resources(
            resources, _names_in(data), mode, depth
        )

        if content.uses_gray_pattern:
            new["/ColorSpace"] = Dictionary(
                {
                    f"/{GRAY_PATTERN_NAME}": Array(
                        [Name.Pattern, Name.DeviceGray]
                    )
                }
            )

        return _Drawing(content.data, new, is_changed or content.is_changed)

    def _externalized(self, data: bytes, resources) -> tuple[bytes, object]:
        """Satır içi görselleri, geçici bir sayfada ayrı nesne yapar."""
        copied = Dictionary(resources)

        if "/XObject" in copied:
            copied["/XObject"] = Dictionary(copied.XObject)

        page = Page(
            self._pdf.make_indirect(
                Dictionary(
                    Type=Name.Page,
                    MediaBox=Array([0, 0, 1, 1]),
                    Resources=copied,
                    Contents=self._pdf.make_stream(data),
                )
            )
        )
        page.externalize_inline_images()

        try:
            return _page_content(page), page.obj.Resources
        except InlineImageError as error:
            raise UnsafeColorError("Satır içi görsel okunamadı.") from error

    def _resources(
        self,
        resources,
        names: set[str],
        mode: ColorMode,
        depth: int,
    ) -> tuple[Dictionary, bool]:
        """İçerikte adı geçmeyen kaynaklar alınmaz. Renk uzayları da
        gerekmez: içerik yalnızca gri kullanır."""
        new = Dictionary()
        is_changed = False

        for category in resources:
            entries = resources[category]

            if category == "/ColorSpace":
                continue

            if not isinstance(entries, Dictionary):
                new[category] = entries
                continue

            kept = Dictionary()

            for name in entries:
                if name[1:] not in names:
                    continue

                value = entries[name]

                if category in _CONVERTED_RESOURCES:
                    value, changed = self._converted(
                        category, value, resources, mode, depth + 1
                    )
                    is_changed = is_changed or changed

                kept[name] = value

            if len(kept):
                new[category] = kept

        return new, is_changed

    def _converted(
        self,
        category: str,
        value,
        parent,
        mode: ColorMode,
        depth: int,
    ) -> tuple[object, bool]:
        if category == "/XObject":
            if value.get("/Subtype") == Name.Image:
                return self._image(value, mode)

            if value.get("/Subtype") == Name.Form:
                return self._form(value, parent, mode, depth)

            raise UnsafeColorError("Tanınmayan çizim nesnesi.")

        if category == "/Font":
            if value.get("/Subtype") != Name.Type3:
                return value, False

            return self._once(
                value, mode, lambda: self._type3(value, parent, mode, depth)
            )

        if category == "/Shading":
            return self._once(
                value, mode, lambda: self._shading(value, mode)
            )

        if value.get("/PatternType") == _TILING:
            return self._form(value, parent, mode, depth)

        return self._once(
            value, mode, lambda: self._shading_pattern(value, mode)
        )

    def _once(
        self,
        source,
        mode: ColorMode,
        convert: Callable[[], tuple[object, bool]],
        context: object = None,
    ) -> tuple[object, bool]:
        """Paylaşılan nesneyi bir kez dönüştürür. Dönüştürülemeyen nesnenin
        hatası da hatırlanır."""
        if not source.is_indirect:
            return convert()

        key = (source.objgen, mode, context)

        if key in self._open:
            raise UnsafeColorError("İçerik kendisini çiziyor.")

        if key not in self._known:
            self._open.add(key)

            try:
                self._known[key] = convert()
            except UnsafeColorError as error:
                self._known[key] = error

            self._open.discard(key)

            if isinstance(self._known[key], tuple):
                new, is_changed = self._known[key]

                if is_changed:
                    self._replaced[source.objgen] = new

        known = self._known[key]

        if isinstance(known, UnsafeColorError):
            raise known

        return known

    def _form(
        self,
        form: Stream,
        parent,
        mode: ColorMode,
        depth: int,
    ) -> tuple[object, bool]:
        """Form veya döşeme deseni. Kendi kaynağı olmayan, çizildiği
        yerinkini kullanır; sonucu oraya bağlıdır. Sayfada kalan kaynaklar
        eksilebildiği için ona, rengi değişmese de kendi kaynakları yazılır."""
        own = form.get("/Resources")
        resources = parent if own is None else own
        context = None if own is not None else resources.unparse()
        inherits = (
            form.get("/PaintType") == _UNCOLORED
            if "/PatternType" in form
            else True
        )

        def convert() -> tuple[object, bool]:
            drawing = self._draw(
                form.read_bytes(), resources, mode, inherits, depth
            )

            if own is not None and not drawing.is_changed:
                return form, False

            new = self._content_stream(drawing.data)

            for key in form:
                if key not in _DROPPED_FORM_KEYS:
                    new[key] = form[key]

            new["/Resources"] = drawing.resources
            group = _gray_group(form)

            if group is not None:
                new["/Group"] = group

            return new, drawing.is_changed

        return self._once(form, mode, convert, context)

    def _type3(
        self,
        font,
        parent,
        mode: ColorMode,
        depth: int,
    ) -> tuple[object, bool]:
        resources = font.get("/Resources", parent)
        glyphs = Dictionary()
        merged = Dictionary()
        is_changed = False

        for name in font.CharProcs:
            drawing = self._draw(
                font.CharProcs[name].read_bytes(),
                resources,
                mode,
                True,
                depth,
            )
            glyphs[name] = self._content_stream(drawing.data)
            is_changed = is_changed or drawing.is_changed

            for category in drawing.resources:
                _merge(merged, category, drawing.resources[category])

        if "/Resources" in font and not is_changed:
            return font, False

        new = Dictionary(font)
        new["/CharProcs"] = glyphs
        new["/Resources"] = merged

        return self._pdf.make_indirect(new), is_changed

    def _shading(self, shading, mode: ColorMode) -> tuple[object, bool]:
        entries = gray_shading(self._pdf, shading, self._probe, mode)

        if not entries:
            return shading, False

        new = (
            copy_stream(self._pdf, shading)
            if isinstance(shading, Stream)
            else self._pdf.make_indirect(Dictionary(shading))
        )

        for key, value in entries.items():
            new[key] = value

        return new, True

    def _shading_pattern(
        self,
        pattern,
        mode: ColorMode,
    ) -> tuple[object, bool]:
        shading, is_changed = self._converted(
            "/Shading", pattern.Shading, None, mode, 0
        )

        if not is_changed:
            return pattern, False

        new = Dictionary(pattern)
        new["/Shading"] = shading

        return self._pdf.make_indirect(new), True

    def _image(self, image: Stream, mode: ColorMode) -> tuple[object, bool]:
        return self._once(image, mode, lambda: self._new_image(image, mode))

    def _new_image(self, image: Stream, mode: ColorMode):
        new = self._gray_image(image, mode)

        if new is None:
            return image, False

        if new.data is None:
            target = copy_stream(self._pdf, image)
        else:
            target = self._pdf.make_stream(b"")

            for key in image:
                if key != "/Length":
                    target[key] = image[key]

        write_gray_image(self._pdf, target, new)
        self._convert_matte(image, target, mode)

        return target, True

    def _gray_image(self, image: Stream, mode: ColorMode) -> GrayImage | None:
        key = (image.objgen, mode)

        if key not in self._images:
            try:
                result = gray_image(
                    self._pdf, image, self._probe, mode, self._dpi(image)
                )
            except UnsafeColorError as error:
                result = error

            if image.objgen[0] > self._source_objects:
                if isinstance(result, UnsafeColorError):
                    raise result

                return result

            self._images[key] = result

        known = self._images[key]

        if isinstance(known, UnsafeColorError):
            raise known

        return known

    def _dpi(self, image: Stream) -> float | None:
        size = (
            None
            if self._usage is None
            else self._usage.display_size(image.objgen)
        )

        if size is None or min(size) <= 0:
            return None

        return POINTS_PER_INCH * min(
            int(image.Width) / size[0], int(image.Height) / size[1]
        )

    def _convert_matte(
        self,
        image: Stream,
        target: Stream,
        mode: ColorMode,
    ) -> None:
        """Renkler saydamlıkla önceden çarpılmışsa zemin rengi de grileşir."""
        mask = image.get("/SMask")

        if mask is None or "/Matte" not in mask:
            return

        color = tuple(float(value) for value in mask.Matte)
        grays = self._probe.grays(self._pdf, image.ColorSpace, [color])
        new = copy_stream(self._pdf, mask)
        new["/Matte"] = Array([round(grays[color], 4)])
        target["/SMask"] = new

    def _annotation_changes(
        self,
        page: Page,
        mode: ColorMode,
    ) -> list[tuple[object, _Entries]]:
        changes = []

        for annotation in page.obj.get("/Annots", []):
            if not isinstance(annotation, Dictionary):
                continue

            entries = {
                **self._color_entry(annotation, "/C", False, mode),
                **self._color_entry(annotation, "/IC", True, mode),
                **self._appearance_entry(annotation, mode),
                **self._default_appearance(annotation, mode),
            }
            settings = annotation.get("/MK")

            if isinstance(settings, Dictionary):
                colors = {
                    **self._color_entry(settings, "/BC", False, mode),
                    **self._color_entry(settings, "/BG", True, mode),
                }

                if colors:
                    entries["/MK"] = _with_entries(settings, colors)

            if entries:
                changes.append((annotation, entries))

        return changes

    def _color_entry(
        self,
        owner,
        key: str,
        is_area: bool,
        mode: ColorMode,
    ) -> _Entries:
        value = owner.get(key)

        if not isinstance(value, Array) or not len(value):
            return {}

        color = tuple(float(item) for item in value)
        space = _SPACE_OF_COUNT.get(len(color), Name.DeviceGray)
        gray = self._probe.grays(self._pdf, space, [color])[color]

        if mode == ColorMode.BLACK_WHITE:
            gray = black_or_white(gray, is_area)

        if color == (gray,):
            return {}

        return {key: Array([round(gray, 3)])}

    def _appearance_entry(self, annotation, mode: ColorMode) -> _Entries:
        appearances = annotation.get("/AP")

        if not isinstance(appearances, Dictionary):
            return {}

        new = Dictionary(appearances)
        is_changed = False

        for key in _APPEARANCES:
            appearance = appearances.get(key)

            if isinstance(appearance, Stream):
                new[key], changed = self._appearance(appearance, mode)
                is_changed = is_changed or changed
            elif isinstance(appearance, Dictionary):
                states = Dictionary()

                for state in appearance:
                    states[state], changed = self._appearance(
                        appearance[state], mode
                    )
                    is_changed = is_changed or changed

                new[key] = states

        return {"/AP": new} if is_changed else {}

    def _appearance(self, value, mode: ColorMode) -> tuple[object, bool]:
        if not isinstance(value, Stream):
            return value, False

        return self._form(value, Dictionary(), mode, 1)

    def _default_appearance(self, annotation, mode: ColorMode) -> _Entries:
        """Alan yeniden çizilirse kullanılacak yazı rengi."""
        value = _inherited(self._pdf, annotation, "/DA")

        if not isinstance(value, String):
            return {}

        content = recolor_content(
            bytes(value),
            lambda name: _space_named(Dictionary(), name),
            lambda space, colors: self._probe.grays(self._pdf, space, colors),
            mode,
            True,
        )

        return (
            {"/DA": String(content.data.strip())} if content.is_changed else {}
        )

    def _content_stream(self, data: bytes) -> Stream:
        return self._pdf.make_stream(
            zlib.compress(data), Filter=Name.FlateDecode
        )


def _page_content(page: Page) -> bytes:
    contents = page.obj.get("/Contents")

    if contents is None:
        return b""

    streams = [contents] if isinstance(contents, Stream) else contents

    return b"\n".join(stream.read_bytes() for stream in streams)


def _space_named(resources, name: str):
    if name in _DEVICE_SPACES:
        return _DEVICE_SPACES[name]

    try:
        return resources["/ColorSpace"][f"/{name}"]
    except KeyError as error:
        raise UnsafeColorError("Renk uzayı tanımlı değil.") from error


def _names_in(data: bytes) -> set[str]:
    return {decode_name(name) for name in set(_USED_NAMES.findall(data))}


def _gray_group(owner) -> Dictionary | None:
    group = owner.get("/Group")

    if not isinstance(group, Dictionary) or "/CS" not in group:
        return None

    new = Dictionary(group)
    new["/CS"] = Name.DeviceGray

    return new


def _with_entries(source: Dictionary, entries: _Entries) -> Dictionary:
    new = Dictionary(source)

    for key, value in entries.items():
        new[key] = value

    return new


def _merge(target: Dictionary, category: str, entries) -> None:
    if category not in target or not isinstance(entries, Dictionary):
        target[category] = entries
        return

    for name in entries:
        target[category][name] = entries[name]


def _inherited(pdf: pikepdf.Pdf, annotation, key: str):
    if annotation.get("/Subtype") != Name.Widget:
        return annotation.get(key)

    node = annotation

    for _ in range(_MAX_DEPTH):
        if not isinstance(node, Dictionary):
            break

        if key in node:
            return node[key]

        node = node.get("/Parent")

    return pdf.Root.get("/AcroForm", {}).get(key)
