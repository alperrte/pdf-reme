"""Sayfa içeriğinin çizim sırasıyla okunması ve bir bölümünün dışarıda
bırakılarak yeniden yazılması."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import Enum

import numpy as np
import pikepdf
from pikepdf import Dictionary, Name, Operator, Stream

from pdf_reme.infrastructure.pdf.enhancement.page_geometry import (
    EVERYWHERE,
    UNIT_SQUARE,
    Rect,
    bounds,
    matrix,
    transform_points,
)

_SHOW_TEXT = frozenset({"Tj", "TJ", "'", '"'})
_FILL_PATH = frozenset({"f", "F", "f*"})
_PAINT_PATH = _FILL_PATH | {"S", "s", "B", "B*", "b", "b*"}
_PATH_POINTS = frozenset({"m", "l", "c", "v", "y"})
# Çizgilerle kurulan dörtgen; son çizgi başa dönebilir.
_FOUR_CORNERS = (["m", "l", "l", "l"], ["m", "l", "l", "l", "l"])
_SET_CLIP = frozenset({"W", "W*"})
_SET_FILL = frozenset({"g", "rg", "k", "cs", "sc", "scn"})
_BEGIN_MARKED = frozenset({"BMC", "BDC"})
_DEVICE_SPACES = frozenset({"/DeviceGray", "/DeviceRGB", "/DeviceCMYK"})
# Bileşen sayısına göre siyah ve beyaz.
_BLACK_AND_WHITE = {
    (0,): 0,
    (1,): 1,
    (0, 0, 0): 0,
    (1, 1, 1): 1,
    (0, 0, 0, 1): 0,
    (0, 0, 0, 0): 1,
}
# Barkod çubuğu ve cetvel çizgisi gibi bundan ince (punto) dikdörtgenler
# zemin değil, ayrıntıdır.
_MIN_BOX_SIDE = 5
_FILLED_TEXT = 0
_INVISIBLE_TEXT = 3
_MAX_FORM_DEPTH = 20
# Birbirini çağırarak çoğalan formları ve aşırı kalabalık içeriği keser.
_MAX_FORMS = 2_000
_MAX_INSTRUCTIONS = 2_000_000
_MAX_MARKS = 200_000
# Açılmış içeriğin toplamı: küçük dosyadan yüzlerce MB içerik çıkabilir.
_MAX_CONTENT_BYTES = 32 * 1024 * 1024
_MASK_KEYS = ("/ImageMask", "/SMask", "/Mask", "/SMaskInData")
_GRAY_SPACES = frozenset({"/DeviceGray", "/G", "/CalGray"})
# Çizimi saydamlaştırmayan değerler.
_PLAIN_SETTINGS = {
    "/ca": (1.0,),
    "/BM": ("/Normal", "/Compatible"),
    "/SMask": ("/None",),
}
_FORM_ENCODING_KEYS = ("/Length", "/Filter", "/DecodeParms", "/Resources")


class MarkKind(str, Enum):
    IMAGE = "image"
    TEXT = "text"
    VECTOR = "vector"


@dataclass(frozen=True)
class Mark:
    """Sayfaya bir şey çizen tek işlem."""

    # Çizim sırası; formların içi de aynı sırada sayılır.
    order: int
    kind: MarkKind
    # Kullanıcı uzayına dönüşüm; görsel, birim kareyi doldurur.
    ctm: np.ndarray
    visible: bool = True
    # Görselde piksel boyutu.
    size: tuple[int, int] = (0, 0)
    # Yalnızca siyah veya beyaz boyar.
    is_bilevel: bool = False
    # Desen veya renk geçişiyle boyanan maske.
    is_patterned: bool = False
    # Ayrıntısı olmayan, eksenlere paralel dolu dikdörtgen.
    is_box: bool = False
    # Maskesiz görsel, alanının her pikselini boyar.
    is_opaque: bool = False
    # Opak görsel `bounds` alanının tamamını örter: saydamlık, düzensiz
    # kırpma veya kapatılabilen katman yok.
    is_solid: bool = False
    # Belgenin kapalı katmanında; ekranda görünmez.
    is_hidden: bool = False
    # Görsel ve çizimin en fazla boyayabileceği alan, kullanıcı uzayında.
    bounds: Rect = EVERYWHERE
    # Sayfa içeriğine gömülü olmayan görselin nesnesi.
    image: Stream | None = None
    # Metinde gösterilen baytlar.
    text: bytes = b""
    # Harfleri font yerine sayfanın içeriği gibi çizilen metin.
    is_drawn_text: bool = False


@dataclass(frozen=True)
class RewrittenContent:
    data: bytes
    resources: Dictionary


# Çizimin sayfada görünür kalıp kalmayacağı.
KeepMark = Callable[[Mark], bool]


@dataclass
class _State:
    ctm: np.ndarray
    text_mode: int = 0
    # Yeniden yazılan içerikte o an geçerli olan mod.
    written_mode: int = 0
    is_type3: bool = False
    clip: Rect = EVERYWHERE
    # Kırpma alanı tam olarak `clip` mi, yoksa onun içinde bir şekil mi?
    is_clip_exact: bool = True
    # Sonraki çizimleri saydamlaştıran ayarlar.
    transparency: frozenset[str] = frozenset()
    # Dolgu siyahsa 0, beyazsa 1, başka renkse None.
    fill: int | None = 0
    is_fill_device: bool = True
    is_fill_pattern: bool = False
    in_layer: bool = False
    is_hidden: bool = False

    def intersect_clip(self, area: Rect, is_exact: bool) -> None:
        self.clip = self.clip.intersect(area)
        self.is_clip_exact = self.is_clip_exact and is_exact

    @property
    def is_axis_aligned(self) -> bool:
        a, b, c, d = self.ctm[:2, :2].ravel()

        return b == c == 0 or a == d == 0

    @property
    def is_pure_fill(self) -> bool:
        return self.fill is not None and not self.transparency


@dataclass
class _Path:
    """Kurulmakta olan yol."""

    points: list[float] = field(default_factory=list)
    operations: list[str] = field(default_factory=list)
    is_clip: bool = False

    def add(self, operation: str, operands) -> None:
        values = [float(value) for value in operands]

        if operation == "re":
            x, y, width, height = values
            values = [x, y, x + width, y, x, y + height]
            values += [x + width, y + height]

        self.points += values
        self.operations.append(operation)

    @property
    def is_rectangle(self) -> bool:
        """Kenarları eksenlere paralel tek dikdörtgenden mi oluşuyor?"""
        if self.operations == ["re"]:
            return True

        if self.operations not in _FOUR_CORNERS:
            return False

        corners = list(zip(self.points[::2], self.points[1::2]))
        first, second, third, fourth = corners[:4]

        return corners[4:] in ([], [first]) and any(
            first[axis] == second[axis]
            and second[1 - axis] == third[1 - axis]
            and third[axis] == fourth[axis]
            and fourth[1 - axis] == first[1 - axis]
            for axis in (0, 1)
        )

    def bounds(self, state: _State) -> Rect:
        if not self.points:
            return Rect(0, 0, 0, 0)

        return bounds(transform_points(state.ctm, self.points))


@dataclass
class _Scope:
    """Sayfa veya form: kendi kaynakları ve yeni XObject sözlüğü."""

    resources: Dictionary
    xobjects: dict = field(default_factory=dict)
    # Kaynak sözlüğü kopyasında yeniden kullanılmaması gereken adlar.
    names: set = field(default_factory=set)


def read_marks(pdf: pikepdf.Pdf, page: pikepdf.Page) -> list[Mark]:
    marks: list[Mark] = []

    def record(mark: Mark) -> bool:
        marks.append(mark)

        return True

    _Writer(pdf, record, dry_run=True).run_page(page)

    return marks


def rewrite_content(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    keep: KeepMark,
) -> RewrittenContent:
    """`keep` dışında kalan görsel ve çizimler atılır; metin görünmez
    olarak kalır. Formlar kopyalanır, paylaşılan nesneler değişmez."""
    return _Writer(pdf, keep, dry_run=False).run_page(page)


class _Writer:
    def __init__(
        self,
        pdf: pikepdf.Pdf,
        keep: KeepMark,
        dry_run: bool,
    ) -> None:
        self._pdf = pdf
        self._keep = keep
        self._dry_run = dry_run
        self._count = 0
        self._forms = 0
        self._instructions = 0
        self._bytes = 0
        self._hidden_layers = _hidden_layers(pdf)

    def run_page(self, page: pikepdf.Page) -> RewrittenContent:
        return self._run(
            page, page.resources, _State(np.identity(3)), 0
        )

    def _run(
        self,
        content,
        resources,
        state: _State,
        depth: int,
    ) -> RewrittenContent:
        if depth > _MAX_FORM_DEPTH:
            raise ValueError("Form iç içe geçmesi çok derin.")

        self._forms += 1

        if self._forms > _MAX_FORMS:
            raise ValueError("Sayfadaki form çağrısı çok fazla.")

        # qpdf bozuk içeriği hata vermeden kırpar; tek iz, ayrıştırma
        # sırasında oluşan uyarılardır.
        self._pdf.get_warnings()
        self._bytes += _content_size(content)

        if self._bytes > _MAX_CONTENT_BYTES:
            raise ValueError("Sayfa içeriği çok büyük.")

        instructions = pikepdf.parse_content_stream(content)

        if self._pdf.get_warnings():
            raise ValueError("İçerik akışı bozuk.")

        self._instructions += len(instructions)

        if self._instructions > _MAX_INSTRUCTIONS:
            raise ValueError("Sayfa içeriği çok kalabalık.")

        scope = _Scope(resources)
        scope.names.update(resources.get("/XObject", {}).keys())
        written: list = []
        stack: list[_State] = []
        # Açık işaretli içeriklerin öncesindeki katman durumu.
        marked: list[tuple[bool, bool]] = []
        path = _Path()

        for instruction in instructions:
            if isinstance(instruction, pikepdf.ContentStreamInlineImage):
                if self._keep_inline_image(instruction.iimage, state):
                    written.append(instruction)

                continue

            operation = str(instruction.operator)
            operands = instruction.operands

            if operation == "q":
                stack.append(replace(state))
            elif operation == "Q":
                # Fazladan Q, sarmalayan dönüşümü bozar.
                if not stack:
                    continue

                # İşaretli içerik q/Q'dan bağımsız sürer.
                layer = state.in_layer, state.is_hidden
                state = stack.pop()
                state.in_layer, state.is_hidden = layer
            elif operation == "cm":
                state.ctm = matrix(operands) @ state.ctm
            elif operation == "Tr":
                state.text_mode = int(operands[0])
                continue
            elif operation == "Tf":
                state.is_type3 = _is_type3(resources, operands[0])
            elif operation == "gs":
                state.transparency = _transparency(
                    state.transparency, resources, operands[0]
                )
            elif operation in _SET_FILL:
                _set_fill(state, operation, operands)
            elif operation in _BEGIN_MARKED:
                marked.append((state.in_layer, state.is_hidden))
                self._enter_layer(state, _layer_of(resources, operands))
            elif operation == "EMC":
                if marked:
                    state.in_layer, state.is_hidden = marked.pop()
            elif operation == "re" or operation in _PATH_POINTS:
                path.add(operation, operands)
            elif operation in _SET_CLIP:
                path.is_clip = True
            elif operation in _SHOW_TEXT:
                self._write_text(instruction, state, written)
                continue
            elif operation == "sh":
                if not self._keep(self._shape(state, EVERYWHERE)):
                    continue
            elif operation in _PAINT_PATH or operation == "n":
                area, finished = path.bounds(state), path
                path = _Path()
                is_box = finished.is_rectangle and state.is_axis_aligned
                is_fill = operation in _FILL_PATH
                kept = operation == "n" or self._keep(
                    self._shape(
                        state,
                        area,
                        is_bilevel=is_fill and state.is_pure_fill,
                        is_box=is_fill
                        and is_box
                        and state.is_clip_exact
                        and min(area.width, area.height) >= _MIN_BOX_SIDE,
                    )
                )

                if finished.is_clip:
                    state.intersect_clip(area, is_box)

                if not kept:
                    # Yol yine de bitmeli: ardından kırpma olabilir.
                    written.append(([], Operator("n")))
                    continue
            elif operation == "Do":
                self._write_xobject(operands[0], scope, state, written, depth)
                continue

            written.append(instruction)

        if self._dry_run:
            return RewrittenContent(b"", resources)

        written.extend(([], Operator("Q")) for _ in stack)
        copied = Dictionary(resources)

        if "/XObject" in copied or scope.xobjects:
            copied["/XObject"] = Dictionary(scope.xobjects)

        return RewrittenContent(
            pikepdf.unparse_content_stream(written), copied
        )

    def _mark(self, kind: MarkKind, state: _State, **details) -> Mark:
        self._count += 1

        if self._count > _MAX_MARKS:
            raise ValueError("Sayfa içeriği çok kalabalık.")

        return Mark(self._count, kind, state.ctm, **details)

    def _shape(self, state: _State, area: Rect, **details) -> Mark:
        return self._mark(
            MarkKind.VECTOR,
            state,
            **details,
            is_hidden=state.is_hidden,
            bounds=area.intersect(state.clip),
        )

    def _picture(
        self,
        state: _State,
        size: tuple[int, int],
        is_mask: bool,
        is_bilevel: bool,
        is_opaque: bool,
        image: Stream | None = None,
    ) -> Mark:
        return self._mark(
            MarkKind.IMAGE,
            state,
            size=size,
            is_bilevel=(
                state.is_pure_fill
                if is_mask
                else is_bilevel and not state.transparency
            ),
            is_patterned=is_mask and state.is_fill_pattern,
            is_opaque=is_opaque,
            is_solid=is_opaque
            and state.is_axis_aligned
            and state.is_clip_exact
            and not state.transparency
            and not state.in_layer,
            is_hidden=state.is_hidden,
            bounds=UNIT_SQUARE.transform(state.ctm).intersect(state.clip),
            image=image,
        )

    def _enter_layer(self, state: _State, layer) -> None:
        if layer is None:
            return

        state.in_layer = True
        state.is_hidden = state.is_hidden or self._is_layer_hidden(layer)

    def _is_layer_hidden(self, layer) -> bool:
        if not isinstance(layer, Dictionary):
            return False

        if layer.get("/Type") != Name.OCMD:
            return self._hidden_layers.contains(layer)

        # Bileşik koşulda bir üyenin kapalı olması yeterli sayılır.
        members = layer.get("/OCGs", [])

        if isinstance(members, Dictionary):
            members = [members]

        return "/VE" in layer or any(
            self._hidden_layers.contains(member) for member in members
        )

    def _keep_inline_image(self, image, state: _State) -> bool:
        is_mask = bool(image.image_mask)

        return self._keep(
            self._picture(
                state,
                (int(image.width), int(image.height)),
                is_mask,
                is_bilevel=int(image.bits_per_component or 8) == 1
                and str(image.colorspace) in _GRAY_SPACES,
                is_opaque=not is_mask,
            )
        )

    def _write_text(self, instruction, state: _State, written: list) -> None:
        # Type3 harfler kendi çizimleridir; Tr onları gizleyemez.
        visible = state.is_type3 or state.text_mode != _INVISIBLE_TEXT
        kept = self._keep(
            self._mark(
                MarkKind.TEXT,
                state,
                visible=visible,
                is_bilevel=state.is_pure_fill
                and state.text_mode == _FILLED_TEXT
                and not state.is_type3,
                is_hidden=state.is_hidden,
                text=_shown_text(instruction.operands),
                is_drawn_text=state.is_type3,
            )
        )

        if state.text_mode > _INVISIBLE_TEXT:
            # Harfler, sonraki çizimler için kırpma alanı olur.
            state.is_clip_exact = False

        if state.is_type3 and not kept:
            return

        mode = state.text_mode if kept else _INVISIBLE_TEXT

        if mode != state.written_mode:
            written.append(([mode], Operator("Tr")))
            state.written_mode = mode

        written.append(instruction)

    def _write_xobject(
        self,
        name,
        scope: _Scope,
        state: _State,
        written: list,
        depth: int,
    ) -> None:
        xobject = scope.resources.get("/XObject", {}).get(str(name))

        if not isinstance(xobject, Stream):
            return

        if xobject.get("/Subtype") == Name.Form:
            form_state = replace(state)

            if "/Matrix" in xobject:
                form_state.ctm = matrix(xobject["/Matrix"]) @ state.ctm

            if "/BBox" in xobject:
                corners = [float(value) for value in xobject["/BBox"]]
                form_state.intersect_clip(
                    bounds(np.reshape(corners, (2, 2))).transform(
                        form_state.ctm
                    ),
                    form_state.is_axis_aligned,
                )

            if state.transparency:
                # Formun içinden geri alınamaz.
                form_state.transparency = state.transparency | {"/Form"}

            self._enter_layer(form_state, xobject.get("/OC"))

            result = self._run(
                xobject,
                xobject.get("/Resources", scope.resources),
                form_state,
                depth + 1,
            )

            if self._dry_run:
                return

            name = self._add_form(xobject, result, scope)
        else:
            image_state = replace(state)
            self._enter_layer(image_state, xobject.get("/OC"))

            if not self._keep(
                self._picture(
                    image_state,
                    _pixel_size(xobject),
                    bool(xobject.get("/ImageMask", False)),
                    _is_bilevel(xobject),
                    is_opaque=not any(key in xobject for key in _MASK_KEYS),
                    image=xobject,
                )
            ):
                return

            scope.xobjects[str(name)] = xobject

        written.append(([Name(str(name))], Operator("Do")))

    def _add_form(
        self,
        form,
        result: RewrittenContent,
        scope: _Scope,
    ) -> str:
        copied = self._pdf.make_stream(result.data)

        for key in list(form):
            if key not in _FORM_ENCODING_KEYS:
                copied[key] = form[key]

        copied["/Resources"] = result.resources
        name = unused_name(scope.names, "/PdfRemeForm")
        scope.names.add(name)
        scope.xobjects[name] = copied

        return name


def _content_size(content) -> int:
    """Sayfanın veya formun açılmış içeriğinin bayt sayısı."""
    if isinstance(content, pikepdf.Page):
        content = content.obj.get("/Contents", pikepdf.Array())

    streams = content if isinstance(content, pikepdf.Array) else [content]

    return sum(
        len(stream.read_bytes())
        for stream in streams
        if isinstance(stream, Stream)
    )


def copy_stream(pdf: pikepdf.Pdf, stream: Stream) -> Stream:
    """Aynı veri ve ayarlarla, ayrı değiştirilebilen akış."""
    copied = pdf.make_stream(stream.read_raw_bytes())

    for key in list(stream.keys()):
        if key != "/Length":
            copied[key] = stream[key]

    return copied


def unused_name(names, prefix: str) -> str:
    number = 0

    while f"{prefix}{number}" in names:
        number += 1

    return f"{prefix}{number}"


def _pixel_size(image) -> tuple[int, int]:
    """Görselin veya ondan ince olan maskesinin boyutu: katmanlı taramada
    harflerin şekli maskededir."""
    masks = (image.get("/SMask"), image.get("/Mask"))
    sizes = [
        (int(item.Width), int(item.Height))
        for item in (image, *masks)
        if isinstance(item, Stream)
    ]

    return max(sizes, key=lambda size: size[0] * size[1])


def _is_bilevel(image) -> bool:
    if (
        int(image.get("/BitsPerComponent", 8)) != 1
        or "/SMask" in image
        or "/Mask" in image
    ):
        return False

    space = image.get("/ColorSpace", Name.DeviceGray)

    if not isinstance(space, pikepdf.Array):
        return str(space) in _GRAY_SPACES

    if space[0] == Name.ICCBased:
        return int(space[1].get("/N", 0)) == 1

    if space[0] != Name.Indexed:
        return space[0] == Name.CalGray

    # Paletin iki rengi siyah ve beyaz olmayabilir.
    palette = space[3]
    colors = (
        palette.read_bytes()
        if isinstance(palette, Stream)
        else bytes(palette)
    )
    half = len(colors) // 2

    return {colors[:half], colors[half:]} == {b"\x00" * half, b"\xff" * half}


def _transparency(current: frozenset[str], resources, name) -> frozenset[str]:
    settings = resources.get("/ExtGState", {}).get(str(name))

    if settings is None:
        return current

    changed = set(current)

    for key, plain in _PLAIN_SETTINGS.items():
        if key not in settings:
            continue

        value = settings[key]

        if isinstance(value, (Dictionary, pikepdf.Array)):
            is_plain = False
        elif isinstance(value, Name):
            is_plain = str(value) in plain
        else:
            is_plain = float(value) in plain

        (changed.discard if is_plain else changed.add)(key)

    return frozenset(changed)


def _set_fill(state: _State, operation: str, operands) -> None:
    state.is_fill_pattern = bool(operands) and isinstance(operands[-1], Name)

    if operation == "cs":
        # Renk uzayı değişince renk siyahtan başlar.
        state.is_fill_device = str(operands[0]) in _DEVICE_SPACES
        state.fill = 0 if state.is_fill_device else None
        return

    if operation in ("g", "rg", "k"):
        state.is_fill_device = True

    state.fill = (
        _BLACK_AND_WHITE.get(tuple(float(value) for value in operands))
        if state.is_fill_device
        else None
    )


def _layer_of(resources, operands):
    """BDC ile açılan katman; başka işaretli içerikte None."""
    if len(operands) != 2 or operands[0] != Name.OC:
        return None

    return resources.get("/Properties", {}).get(str(operands[1]))


@dataclass(frozen=True)
class _HiddenLayers:
    """Belge açıldığında kapalı olan katmanlar."""

    is_off_by_default: bool
    exceptions: frozenset[tuple[int, int]]

    def contains(self, layer) -> bool:
        return self.is_off_by_default != (layer.objgen in self.exceptions)


def _hidden_layers(pdf: pikepdf.Pdf) -> _HiddenLayers:
    default = pdf.Root.get("/OCProperties", {}).get("/D", {})
    is_off = default.get("/BaseState") == Name.OFF

    return _HiddenLayers(
        is_off,
        frozenset(
            layer.objgen
            for layer in default.get("/ON" if is_off else "/OFF", [])
        ),
    )


def _shown_text(operands) -> bytes:
    shown = b""

    for operand in operands:
        items = operand if isinstance(operand, pikepdf.Array) else [operand]
        shown += b"".join(
            bytes(item) for item in items if isinstance(item, pikepdf.String)
        )

    return shown


def _is_type3(resources, name) -> bool:
    font = resources.get("/Font", {}).get(str(name))

    return font is not None and font.get("/Subtype") == Name.Type3
