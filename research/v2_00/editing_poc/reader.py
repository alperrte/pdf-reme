"""Sayfadaki harflerin, görsellerin ve çizgilerin, onları üreten içerik
işlemiyle birlikte okunması."""

from collections import Counter
from dataclasses import dataclass, field, replace
from enum import Enum

import pikepdf
from pikepdf import Array, Dictionary, Name, Stream, String

from pdf_reme.infrastructure.pdf.enhancement.page_geometry import (
    PageFrame,
    operands,
)

from .content import (
    INLINE_IMAGE,
    MAX_CONTENT_BYTES,
    MAX_INSTRUCTIONS,
    ContentLimitError,
    ContentSource,
    DamagedContentError,
    Instruction,
    Patch,
)
from .fonts import PdfFont
from .matrices import IDENTITY, Box, Matrix, Point, apply, multiply
from .structure import StructureTree, UnreadableStructureError, text_keys

MAX_FORM_DEPTH = 20
MAX_FORMS = 2_000
MAX_GLYPHS = 200_000
_MAX_STATE_DEPTH = 1_000
# Bundan ince dolgulu dikdörtgen çizgi sayılır (punto).
_THIN = 2.0
_INVISIBLE_MODE = 3
_FIRST_CLIP_MODE = 4
INVISIBLE_MODES = frozenset({_INVISIBLE_MODE, 7})
# Yalnızca dış çizgi: harfin alanı boyanmadığı için görünürlüğü ölçülemez.
_OUTLINE_MODE = 1
_UNIT_CORNERS = ((0, 0), (1, 0), (1, 1), (0, 1))

SHOW_OPERATORS = frozenset({"Tj", "TJ", "'", '"'})
_STROKES = frozenset({"S", "s", "B", "B*", "b", "b*"})
_PATH_ENDS = frozenset({"f", "F", "f*", "n", *_STROKES})
# Harflerin yerini veya kimliğini etkilemeyen, bilinen işlemler.
# fmt: off
_NEUTRAL = frozenset({
    "w", "J", "j", "M", "d", "ri", "i", "CS", "cs", "SC", "SCN",
    "sc", "scn", "G", "g", "RG", "rg", "K", "k", "sh", "MP", "DP", "BX",
    "EX", "d0", "d1",
})
# fmt: on

# İçerik işleminin bulunduğu yer: sayfadan başlayarak form çizen `Do`
# işlemlerinin sıraları. Boşsa sayfanın kendi içeriğidir.
Scope = tuple[int, ...]


class Reason(Enum):
    """Düzenlemeye engel olan durumlar."""

    # Sayfanın tamamını etkiler.
    DAMAGED_CONTENT = "damaged_content"
    LIMIT_EXCEEDED = "limit_exceeded"
    CYCLIC_FORM = "cyclic_form"
    # Tek harfi etkiler.
    UNKNOWN_CHARACTER = "unknown_character"
    CONFLICTING_UNICODE = "conflicting_unicode"
    TYPE3_FONT = "type3_font"
    UNREADABLE_FONT = "unreadable_font"
    INVISIBLE_TEXT = "invisible_text"
    CLIPPING_TEXT = "clipping_text"
    OUTLINED_TEXT = "outlined_text"
    # Kopyalanan metin sayfadakinin yerine geçen ayrı bir metindir.
    ACTUAL_TEXT = "actual_text"
    # Alternatif metin veya kısaltmanın açılımı eskisini anlatmayı sürdürürdü.
    ALTERNATE_TEXT = "alternate_text"
    UNREADABLE_STRUCTURE = "unreadable_structure"


@dataclass(frozen=True, slots=True)
class TextState:
    font: PdfFont | None = None
    font_name: str = ""
    # Fontu seçen işlemin yeri; adı yalnızca orada geçerlidir.
    font_scope: Scope = ()
    size: float = 0.0
    char_spacing: float = 0.0
    word_spacing: float = 0.0
    scale: float = 1.0
    leading: float = 0.0
    rise: float = 0.0
    mode: int = 0

    def advance(self, width: float, *, is_space: bool) -> float:
        """Harften sonra kalemin gittiği yol (metin uzayı)."""
        extra = self.char_spacing + (self.word_spacing if is_space else 0)

        return (width * self.size + extra) * self.scale


@dataclass(frozen=True, slots=True, eq=False)
class TextShow:
    """Metin yazan bir işlem. `elements`: bayt dizileri ve TJ araları."""

    scope: Scope
    instruction: Instruction
    elements: tuple[bytes | float, ...]
    state: TextState
    # Metin uzayından sayfanın kullanıcı uzayına.
    matrix: Matrix
    clip: Box


@dataclass(frozen=True, slots=True, eq=False)
class Glyph:
    show: TextShow
    # Kodun yeri: kaçıncı dizi, dizinin kaçıncı baytı.
    element: int
    position: int
    code: int
    text: str | None
    # İşlemin başlangıcına göre yeri ve ilerlemesi (metin uzayı).
    start: float
    advance: float
    # Sol alt, sağ alt, sağ üst, sol üst (kullanıcı uzayı).
    quad: tuple[Point, Point, Point, Point]
    reasons: frozenset[Reason]

    @property
    def place(self) -> tuple[int, int]:
        """İşlemdeki sırası."""
        return self.element, self.position

    @property
    def origin(self) -> Point:
        return apply(self.show.matrix, self.start, self.show.state.rise)

    @property
    def end(self) -> Point:
        """Sonraki harfin başlaması gereken yer."""
        return apply(
            self.show.matrix,
            self.start + self.advance,
            self.show.state.rise,
        )


@dataclass(frozen=True, slots=True, eq=False)
class ImageOccurrence:
    scope: Scope
    instruction: Instruction
    # Satır içi görselde boştur.
    name: str
    resource: tuple[int, int] | None
    matrix: Matrix
    clip: Box

    @property
    def quad(self) -> tuple[Point, ...]:
        return tuple(apply(self.matrix, x, y) for x, y in _UNIT_CORNERS)


@dataclass(frozen=True)
class ScopeContent:
    """Sayfanın veya bir form kullanımının içeriği."""

    container: pikepdf.Page | Stream
    resources: Dictionary
    source: ContentSource
    instructions: list[Instruction]


@dataclass
class PageContent:
    index: int
    # Kullanıcı uzayından, sayfanın ekranda göründüğü uzaya.
    to_display: Matrix = IDENTITY
    scopes: dict[Scope, ScopeContent] = field(default_factory=dict)
    glyphs: list[Glyph] = field(default_factory=list)
    images: list[ImageOccurrence] = field(default_factory=list)
    lines: list[tuple[Point, Point]] = field(default_factory=list)
    unknown_operators: Counter = field(default_factory=Counter)
    problems: set[Reason] = field(default_factory=set)
    # Düzenleyicinin içeriğe yazdıkları; çıktı denetimi bunlarla yapılır.
    changes: dict[Scope, list[Patch]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _State:
    # Görünen alanı çevreleyen kutu: sayfa, form ve kırpma yolları. Dörtgen
    # olmayan kırpmada gerçek alandan büyüktür.
    clip: Box
    ctm: Matrix = IDENTITY
    text: TextState = TextState()
    # Formu çizen işlemin içinde bulunduğu işaretli içeriklerden gelenler.
    marked: frozenset[Reason] = frozenset()


def read_page(pdf: pikepdf.Pdf, index: int) -> PageContent:
    content = PageContent(index)
    page = pdf.pages[index]

    try:
        visible = _box(page.mediabox).intersection(_box(page.cropbox))
        content.to_display = tuple(operands(PageFrame.of(page).to_display))
        _Reader(content, StructureTree(pdf)).read(
            page, page_resources(page), (), _State(visible), ()
        )
    except ContentLimitError:
        content.problems.add(Reason.LIMIT_EXCEEDED)
    except (
        DamagedContentError,
        pikepdf.PdfError,
        ArithmeticError,
        AttributeError,
        LookupError,
        TypeError,
        ValueError,
    ):
        # Güvenilmeyen girdi: beklenmeyen türde işlenen veya kaynak.
        content.problems.add(Reason.DAMAGED_CONTENT)

    return content


def page_resources(page: pikepdf.Page) -> Dictionary:
    """Kaynaklar üst düğümden gelebilir; belge değiştirilmez."""
    node, seen = page.obj, set()

    while isinstance(node, Dictionary):
        found = node.get("/Resources")

        if isinstance(found, Dictionary):
            return found

        if node.objgen in seen:
            break

        seen.add(node.objgen)
        node = node.get("/Parent")

    return Dictionary()


class _Reader:
    def __init__(
        self, content: PageContent, structure: StructureTree
    ) -> None:
        self._content = content
        self._structure = structure
        self._marks: dict[tuple, frozenset[Reason]] = {}
        self._fonts: dict[tuple[int, int], PdfFont] = {}
        self._sources: dict[tuple[int, int], tuple] = {}
        self._content_bytes = 0
        self._instruction_count = 0
        self._form_count = 0

    def read(
        self,
        container,
        resources: Dictionary,
        scope: Scope,
        state: _State,
        active: tuple[tuple[int, int], ...],
    ) -> None:
        source, instructions = self._parsed(container)
        self._instruction_count += len(instructions)

        if self._instruction_count > MAX_INSTRUCTIONS:
            raise ContentLimitError("İçerik çok kalabalık.")

        self._content.scopes[scope] = ScopeContent(
            container, resources, source, instructions
        )
        _ScopeReader(self, self._content, resources, scope, state, active).run(
            instructions
        )

    def _parsed(self, container) -> tuple[ContentSource, list[Instruction]]:
        """Aynı form sayfada yüzlerce kez çizilebilir; bir kez okunur."""
        key = container.objgen

        if key not in self._sources:
            source = ContentSource.of(container)
            self._content_bytes += len(source.data)

            if self._content_bytes > MAX_CONTENT_BYTES:
                raise ContentLimitError("Sayfa ve formları çok büyük.")

            self._sources[key] = source, source.instructions()

        return self._sources[key]

    def count_form(self) -> None:
        self._form_count += 1

        if self._form_count > MAX_FORMS:
            raise ContentLimitError("Sayfada çok fazla form var.")

    def structure_reasons(
        self, container: pikepdf.Object, mcid: int | None = None
    ) -> frozenset[Reason]:
        """Bkz. `StructureTree.keys_over`."""
        if not self._structure.exists:
            return frozenset()

        key = container.objgen, mcid

        if key not in self._marks:
            try:
                found = _text_reasons(self._structure.keys_over(container, mcid))
            except UnreadableStructureError:
                found = frozenset({Reason.UNREADABLE_STRUCTURE})

            self._marks[key] = found

        return self._marks[key]

    def font(self, resource) -> PdfFont:
        key = resource.objgen

        if key == (0, 0):
            return PdfFont(resource)

        if key not in self._fonts:
            self._fonts[key] = PdfFont(resource)

        return self._fonts[key]


class _ScopeReader:
    def __init__(
        self,
        reader: _Reader,
        content: PageContent,
        resources: Dictionary,
        scope: Scope,
        state: _State,
        active: tuple[tuple[int, int], ...],
    ) -> None:
        self._reader = reader
        self._content = content
        self._resources = resources
        self._scope = scope
        self._state = state
        self._active = active
        self._stack: list[_State] = []
        self._matrix = self._line = IDENTITY
        # Açık işaretli içerikler: her birinde düzenlemeye engel olanlar.
        self._marks: list[frozenset[Reason]] = []
        self._path: list[tuple[Point, Point]] = []
        self._thin: list[tuple[Point, Point]] = []
        self._path_points: list[Point] = []
        self._is_clipping = False
        self._text_clip: list[Point] = []
        self._start = self._current = (0.0, 0.0)

    def run(self, instructions: list[Instruction]) -> None:
        for item in instructions:
            self._handle(item)

    def _handle(self, item: Instruction) -> None:
        operator, values = item.operator, item.operands

        match operator:
            case "q":
                if len(self._stack) >= _MAX_STATE_DEPTH:
                    raise ContentLimitError("Durum yığını çok derin.")

                self._stack.append(self._state)
            case "Q":
                if self._stack:
                    self._state = self._stack.pop()
            case "cm":
                self._state = replace(
                    self._state,
                    ctm=multiply(_matrix(values), self._state.ctm),
                )
            case "BT":
                self._matrix = self._line = IDENTITY
            case "ET":
                self._clip_to(self._text_clip)
                self._text_clip = []
            case "Tm":
                self._matrix = self._line = _matrix(values)
            case "Td":
                self._move(*_numbers(values))
            case "TD":
                x, y = _numbers(values)
                self._set_text(leading=-y)
                self._move(x, y)
            case "T*":
                self._next_line()
            case "Tf":
                self._select_font(values)
            case "Tc":
                self._set_text(char_spacing=float(values[0]))
            case "Tw":
                self._set_text(word_spacing=float(values[0]))
            case "Tz":
                self._set_text(scale=float(values[0]) / 100)
            case "TL":
                self._set_text(leading=float(values[0]))
            case "Ts":
                self._set_text(rise=float(values[0]))
            case "Tr":
                self._set_text(mode=int(values[0]))
            case "gs":
                self._apply_graphics_state(values[0])
            case "Tj" | "TJ" | "'" | '"':
                self._show(item)
            case "Do":
                self._draw(item)
            case _ if operator == INLINE_IMAGE:
                self._add_image(item, "", None)
            case "BMC" | "BDC":
                self._marks.append(self._mark_reasons(values))
            case "EMC":
                if self._marks:
                    self._marks.pop()
            case "m" | "l" | "c" | "v" | "y" | "re" | "h":
                self._extend_path(operator, _numbers(values))
            case "W" | "W*":
                self._is_clipping = True
            case _ if operator in _PATH_ENDS:
                self._end_path(operator)
            case _ if operator not in _NEUTRAL:
                self._content.unknown_operators[operator] += 1

    # Metin

    def _set_text(self, **changes) -> None:
        self._state = replace(
            self._state, text=replace(self._state.text, **changes)
        )

    def _move(self, x: float, y: float) -> None:
        self._line = multiply((1, 0, 0, 1, x, y), self._line)
        self._matrix = self._line

    def _next_line(self) -> None:
        self._move(0, -self._state.text.leading)

    def _select_font(self, values) -> None:
        resource = self._resources.get("/Font", {}).get(str(values[0]))
        self._set_text(
            font=self._reader.font(resource) if resource else None,
            font_name=str(values[0]),
            font_scope=self._scope,
            size=float(values[1]),
        )

    def _apply_graphics_state(self, name) -> None:
        values = self._resources.get("/ExtGState", {}).get(str(name), {})
        font = values.get("/Font")

        if font is not None:
            # Adı olmadığı için sonradan yeniden seçilemez.
            self._set_text(
                font=self._reader.font(font[0]),
                font_name="",
                size=float(font[1]),
            )

    def _show(self, item: Instruction) -> None:
        values = item.operands

        if item.operator == '"':
            self._set_text(
                word_spacing=float(values[0]), char_spacing=float(values[1])
            )

        if item.operator in ("'", '"'):
            self._next_line()

        shown = values[-1]
        elements = tuple(
            bytes(value) if isinstance(value, String) else float(value)
            for value in (shown if isinstance(shown, Array) else [shown])
        )
        state = self._state.text
        show = TextShow(
            self._scope,
            item,
            elements,
            state,
            multiply(self._matrix, self._state.ctm),
            self._state.clip,
        )

        if state.font is None:
            # Genişlikler bilinmediği için sonraki metnin yeri de bilinmez.
            raise DamagedContentError("Metnin fontu bulunamadı.")

        pen = 0.0

        for index, element in enumerate(elements):
            if isinstance(element, float):
                pen -= element / 1000 * state.size * state.scale
                continue

            for position, code in state.font.codes(element):
                if len(self._content.glyphs) >= MAX_GLYPHS:
                    raise ContentLimitError("Sayfada çok fazla harf var.")

                glyph = self._glyph(show, index, position, code, pen)
                self._content.glyphs.append(glyph)
                pen += glyph.advance

                if state.mode >= _FIRST_CLIP_MODE:
                    self._text_clip += glyph.quad

        self._matrix = multiply((1, 0, 0, 1, pen, 0), self._matrix)

    def _glyph(
        self,
        show: TextShow,
        element: int,
        position: int,
        code: int,
        pen: float,
    ) -> Glyph:
        state, font = show.state, show.state.font
        width = font.width(code)
        text = font.text(code)
        right = pen + width * state.size * state.scale
        bottom = font.descent * state.size + state.rise
        top = font.ascent * state.size + state.rise

        return Glyph(
            show,
            element,
            position,
            code,
            text,
            pen,
            state.advance(width, is_space=is_word_space(font, code)),
            tuple(
                apply(show.matrix, x, y)
                for x, y in (
                    (pen, bottom),
                    (right, bottom),
                    (right, top),
                    (pen, top),
                )
            ),
            self._reasons(state, code, text),
        )

    def _reasons(
        self, state: TextState, code: int, text: str | None
    ) -> frozenset[Reason]:
        found = set()

        if text is None:
            found.add(Reason.UNKNOWN_CHARACTER)

        if state.font.has_conflicting_text(code):
            found.add(Reason.CONFLICTING_UNICODE)

        if state.font.is_type3:
            found.add(Reason.TYPE3_FONT)
        elif state.font.problem:
            found.add(Reason.UNREADABLE_FONT)

        if state.mode == _INVISIBLE_MODE:
            found.add(Reason.INVISIBLE_TEXT)
        elif state.mode >= _FIRST_CLIP_MODE:
            found.add(Reason.CLIPPING_TEXT)
        elif state.mode == _OUTLINE_MODE:
            found.add(Reason.OUTLINED_TEXT)

        return self._marked.union(found)

    @property
    def _marked(self) -> frozenset[Reason]:
        return self._state.marked.union(*self._marks)

    def _mark_reasons(self, values) -> frozenset[Reason]:
        properties = values[-1] if len(values) > 1 else None

        if isinstance(properties, Name):
            properties = self._resources.get("/Properties", {}).get(
                str(properties)
            )

        if not isinstance(properties, Dictionary):
            return frozenset()

        found = _text_reasons(text_keys(properties))

        if "/MCID" in properties:
            container = self._content.scopes[self._scope].container
            found |= self._reader.structure_reasons(
                getattr(container, "obj", container), int(properties.MCID)
            )

        return found

    # Görseller ve formlar

    def _draw(self, item: Instruction) -> None:
        name = str(item.operands[0])
        resource = self._resources.get("/XObject", {}).get(name)

        if not isinstance(resource, Stream):
            return

        if resource.get("/Subtype") == Name.Image:
            self._add_image(item, name, resource.objgen)
        elif resource.get("/Subtype") == Name.Form:
            self._enter_form(item, resource)

    def _add_image(
        self,
        item: Instruction,
        name: str,
        resource: tuple[int, int] | None,
    ) -> None:
        self._content.images.append(
            ImageOccurrence(
                self._scope,
                item,
                name,
                resource,
                self._state.ctm,
                self._state.clip,
            )
        )

    def _enter_form(self, item: Instruction, form: Stream) -> None:
        if form.objgen in self._active:
            self._content.problems.add(Reason.CYCLIC_FORM)
            return

        if len(self._active) >= MAX_FORM_DEPTH:
            raise ContentLimitError("Formlar çok derin.")

        self._reader.count_form()
        matrix = multiply(
            _matrix(form.get("/Matrix", IDENTITY)), self._state.ctm
        )
        clip = self._state.clip

        if "/BBox" in form:
            corners = _box(form["/BBox"]).corners
            clip = clip.intersection(
                Box.around(apply(matrix, *point) for point in corners)
            )

        marked = self._marked

        if "/StructParent" in form:
            marked |= self._reader.structure_reasons(form)

        self._reader.read(
            form,
            # Eski dosyalarda formun kaynağı olmayabilir.
            form.get("/Resources", self._resources),
            (*self._scope, item.index),
            replace(
                self._state,
                ctm=matrix,
                clip=clip,
                marked=marked,
            ),
            (*self._active, form.objgen),
        )

    # Yollar: kırpma alanı ve çizgiler (tablo adayları için)

    def _extend_path(self, operator: str, values: tuple) -> None:
        if operator != "re":
            self._path_points += zip(values[::2], values[1::2])

        match operator:
            case "m":
                self._start = self._current = values
            case "l":
                self._path.append((self._current, values))
                self._current = values
            case "c" | "v" | "y":
                self._current = values[-2:]
            case "h":
                self._path.append((self._current, self._start))
                self._current = self._start
            case "re":
                x, y, width, height = values
                corners = (
                    (x, y),
                    (x + width, y),
                    (x + width, y + height),
                    (x, y + height),
                )
                self._path_points += corners
                self._path += zip(corners, (*corners[1:], corners[0]))

                if abs(height) <= _THIN:
                    middle = y + height / 2
                    self._thin.append(((x, middle), (x + width, middle)))
                elif abs(width) <= _THIN:
                    middle = x + width / 2
                    self._thin.append(((middle, y), (middle, y + height)))

    def _end_path(self, operator: str) -> None:
        ctm = self._state.ctm

        if operator != "n":
            painted = self._path if operator in _STROKES else self._thin
            self._content.lines += [
                (apply(ctm, *start), apply(ctm, *end))
                for start, end in painted
            ]

        if self._is_clipping:
            self._clip_to([apply(ctm, *point) for point in self._path_points])

        self._path, self._thin, self._path_points = [], [], []
        self._is_clipping = False

    def _clip_to(self, points: list[Point]) -> None:
        if points:
            self._state = replace(
                self._state,
                clip=self._state.clip.intersection(Box.around(points)),
            )


def _text_reasons(keys: frozenset[str]) -> frozenset[Reason]:
    return frozenset(
        Reason.ACTUAL_TEXT if key == "/ActualText" else Reason.ALTERNATE_TEXT
        for key in keys
    )


def is_word_space(font: PdfFont, code: int) -> bool:
    """Tw yalnızca tek baytlık 32 koduna uygulanır."""
    return font.code_size == 1 and code == ord(" ")


def _numbers(values) -> tuple[float, ...]:
    return tuple(float(value) for value in values)


def _box(values) -> Box:
    x, y, other_x, other_y = _numbers(values)

    return Box.around(((x, y), (other_x, other_y)))


def _matrix(values) -> Matrix:
    a, b, c, d, e, f = _numbers(values)

    return a, b, c, d, e, f
