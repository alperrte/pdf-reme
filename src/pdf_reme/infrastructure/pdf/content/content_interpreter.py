"""Komutları sırayla uygular: grafik durumu, metin durumu ve çizilenler
(ISO 32000-1, 8.4, 8.10 ve 9)."""

from collections.abc import Callable
from copy import copy

from pikepdf import Array, Dictionary, Name, Object, Stream

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Matrix
from pdf_reme.domain.document.occurrences import (
    FormOccurrence,
    ImageOccurrence,
)
from pdf_reme.domain.document.page_content import (
    ContentIssueKind,
    UnresolvedText,
)
from pdf_reme.domain.document.source import (
    FormPath,
    ResourceCategory,
    ResourceReference,
    SourceReference,
)
from pdf_reme.domain.document.text import (
    ColorSpace,
    Glyph,
    TextRenderingMode,
    TextStyle,
    Unresolved,
)
from pdf_reme.domain.document.values import DocumentValueError
from pdf_reme.infrastructure.pdf.content.graphics_state import (
    UNKNOWN_PAINT,
    FontSelection,
    GraphicsState,
    Paint,
    device_paint,
    initial_paint,
    with_color,
)
from pdf_reme.infrastructure.pdf.content.instructions import (
    INLINE_IMAGE,
    Instruction,
    Operand,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.marked_content import (
    ALTERNATE_TEXT,
    HIDDEN_LAYER,
    NO_REASONS,
    UNREADABLE_MARK,
    MarkStack,
    read_mark_properties,
)
from pdf_reme.infrastructure.pdf.content.page_collector import PageCollector
from pdf_reme.infrastructure.pdf.content.resources import (
    COLOR_SPACES,
    ResourceScope,
    form_scope,
    object_id,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.content.text_object import (
    TextObject,
    TextRun,
    UnplaceableTextError,
    read_elements,
)
from pdf_reme.infrastructure.pdf.pypdf_errors import PDF_READ_ERRORS

_GRAPHICS_STATES = "/ExtGState"
_PROPERTIES = "/Properties"
_OPTIONAL_CONTENT_TAG = "/OC"
_PERCENT = 100
_UNREADABLE_FONT = FontSelection(
    Unresolved.UNKNOWN, EditabilityReason.DAMAGED_CONTENT
)
# Okunamayan kip (None) kırpıyor olabilir.
_CLIPPING_MODES = frozenset(
    {
        None,
        TextRenderingMode.FILL_CLIP,
        TextRenderingMode.STROKE_CLIP,
        TextRenderingMode.FILL_STROKE_CLIP,
        TextRenderingMode.CLIP,
    }
)
# Okunan hiçbir değeri değiştirmeyen işleçler: çizgi biçimi, yol, gölge,
# işaret noktası ve Type3 harf ölçüsü.
_NEUTRAL_OPERATORS = frozenset(
    {
        *("w", "J", "j", "M", "d", "ri", "i"),
        *("m", "l", "c", "v", "y", "re", "h", "n", "sh"),
        *("S", "s", "f", "F", "f*", "B", "B*", "b", "b*"),
        *("MP", "DP", "d0", "d1"),
    }
)


class ContentInterpreter:
    """Sayfanın veya bir form kullanımının içeriği. Her içerik kendi `q`
    yığını ve metin nesnesiyle okunur; formdaki hiçbir değişiklik onu çizen
    içeriğe geçmez."""

    def __init__(
        self,
        collector: PageCollector,
        scope: ResourceScope,
        state: GraphicsState,
        container: Object,
        *,
        marks: frozenset[EditabilityReason] = NO_REASONS,
        form_path: FormPath = (),
        active_forms: frozenset[tuple[int, int]] = frozenset(),
        is_doubtful: bool = False,
    ) -> None:
        self._collector = collector
        self._scope = scope
        self._state = state
        # Sayfa veya form; etiket ağacındaki karşılığı ondan bulunur.
        self._container = container
        self._marks = MarkStack(marks)
        self._form_path = form_path
        # Kendini çizen formu bulmak için, içinde bulunulan formlar.
        self._active_forms = active_forms
        # Durumu değiştirmiş olabilecek bir içerik anlaşılamadı; sonraki
        # nesnelerin yeri ve biçimi kesin sayılamaz.
        self._is_doubtful = is_doubtful
        self._saved: list[GraphicsState] = []
        self._text: TextObject | None = None
        self._clips_with_text = False
        self._compatibility_depth = 0
        # Son yazının biçimi ve onu belirleyen değerler.
        self._style_key: tuple[object, ...] | None = None
        self._shown_style: TextStyle | None = None

    def run(self, streams: ContentStreams) -> None:
        self._streams = streams

        if not read_instructions(
            streams, self._apply, self._collector.budget
        ):
            self._collector.report(ContentIssueKind.DAMAGED_CONTENT)

    def _apply(self, instruction: Instruction) -> None:
        self._collector.budget.spend("instructions")
        self._instruction = instruction
        self._source: SourceReference | None = None
        operator = instruction.operator

        if operator in _NEUTRAL_OPERATORS:
            return

        if operator not in _OPERATORS:
            if not self._compatibility_depth:
                self._report(ContentIssueKind.UNKNOWN_OPERATOR)
                self._is_doubtful = True

            return

        handler, signature = _OPERATORS[operator]
        operands = instruction.operands

        if signature is None:
            handler(self, operands)
        elif operands is not None and len(operands) == len(signature) and all(
            map(isinstance, operands, signature)
        ):
            handler(self, *operands)
        else:
            self._report(ContentIssueKind.INVALID_OPERANDS)
            handler(self, *(None for _ in signature))

    def _current_source(self) -> SourceReference:
        """Komutun ürettiği bütün nesneler aynı referansı paylaşır."""
        if self._source is None:
            item = self._instruction
            self._source = SourceReference(
                self._collector.page,
                self._form_path,
                item.index,
                self._streams.span(item.start, item.end),
            )

        return self._source

    def _report(self, kind: ContentIssueKind) -> None:
        self._collector.report(kind, self._current_source())

    # Grafik durumu

    def _save(self) -> None:
        self._collector.budget.ensure_depth(
            "state_depth", len(self._saved) + 1
        )
        self._saved.append(copy(self._state))

        if self._text is not None:
            self._report(ContentIssueKind.UNBALANCED_STATE)

    def _restore(self) -> None:
        if self._saved:
            self._state = self._saved.pop()
        else:
            self._report(ContentIssueKind.UNBALANCED_STATE)

        if self._text is not None:
            # Metin nesnesinde `q … Q` geçersizdir. PDF metin matrisini
            # saklamaz, bazı görüntüleyiciler saklar; yer belirsizdir.
            self._report(ContentIssueKind.UNBALANCED_STATE)
            self._text.set_matrix(None)

    def _transform(self, *values: float | None) -> None:
        if None in values or self._state.ctm is None:
            self._state.ctm = None
            return

        try:
            self._state.ctm = Matrix(*values) @ self._state.ctm
        except DocumentValueError:
            self._report(ContentIssueKind.INVALID_GEOMETRY)
            self._state.ctm = None

    def _clip(self) -> None:
        self._state.is_clipped = True

    def _apply_parameters(self, name: str | None) -> None:
        entries = self._scope.category(_GRAPHICS_STATES)
        parameters = (
            None if entries is None or name is None else entries.get(name)
        )

        if not isinstance(parameters, Dictionary):
            if name is None:
                # Hangi durumun seçildiği, dolayısıyla fontu da değiştirip
                # değiştirmediği bilinmiyor.
                self._lose_font()
            else:
                self._report(ContentIssueKind.MISSING_RESOURCE)

            self._state.lose_transparency()
            return

        self._state.apply_transparency(parameters)

        if "/Font" in parameters:
            self._select_font(name, parameters.get("/Font"))

    def _select_font(self, name: str, selection: Object) -> None:
        """`gs` ile seçilen fontun kaynak adı yoktur; model onu
        gösteremez."""
        try:
            value, size = selection[0], float(selection[1])
            key = object_id(value) or (
                self._scope.key, _GRAPHICS_STATES, name,
            )
        except PDF_READ_ERRORS:
            self._report(ContentIssueKind.INVALID_OPERANDS)
            self._lose_font()
            return

        self._state.font = FontSelection(
            Unresolved.UNSUPPORTED, self._collector.font(key, value)
        )
        self._state.size = size

    def _lose_font(self) -> None:
        self._state.font = _UNREADABLE_FONT
        self._state.size = None

    # Renk; `paint`, durumun `fill` veya `stroke` alanıdır.

    def _set_device_color(
        self,
        paint: str,
        space: ColorSpace,
        components: tuple[float | None, ...],
    ) -> None:
        setattr(
            self._state,
            paint,
            UNKNOWN_PAINT
            if None in components
            else device_paint(
                space, components, self._scope.category(COLOR_SPACES)
            ),
        )

    def _set_color_space(self, paint: str, name: str | None) -> None:
        initial = None

        if name is not None:
            initial = initial_paint(name, self._scope.category(COLOR_SPACES))

            if initial is None:
                self._report(ContentIssueKind.MISSING_RESOURCE)

        setattr(self._state, paint, initial or UNKNOWN_PAINT)

    def _set_color(
        self, paint: str, operands: tuple[Operand, ...] | None
    ) -> None:
        current: Paint = getattr(self._state, paint)
        changed = None if operands is None else with_color(current, operands)

        if changed is None:
            self._report(ContentIssueKind.INVALID_OPERANDS)
            changed = Paint(current.space, Unresolved.UNKNOWN)

        setattr(self._state, paint, changed)

    # Metin durumu

    def _set_character_spacing(self, value: float | None) -> None:
        self._state.character_spacing = value

    def _set_word_spacing(self, value: float | None) -> None:
        self._state.word_spacing = value

    def _set_horizontal_scale(self, percent: float | None) -> None:
        self._state.horizontal_scale = (
            None if percent is None else percent / _PERCENT
        )

    def _set_leading(self, value: float | None) -> None:
        self._state.leading = value

    def _set_rise(self, value: float | None) -> None:
        self._state.rise = value

    def _set_rendering_mode(self, value: float | None) -> None:
        try:
            self._state.rendering_mode = (
                None if value is None else TextRenderingMode(value)
            )
        except ValueError:
            self._report(ContentIssueKind.INVALID_OPERANDS)
            self._state.rendering_mode = None

    def _set_font(self, name: str | None, size: float | None) -> None:
        self._state.size = size

        if name is None:
            self._state.font = _UNREADABLE_FONT
            return

        found = self._scope.find(ResourceCategory.FONT, name)

        if found is None:
            self._report(ContentIssueKind.MISSING_RESOURCE)
            self._state.font = FontSelection(
                Unresolved.UNKNOWN, EditabilityReason.UNSUPPORTED_FONT
            )
            return

        reference, value = found
        self._state.font = FontSelection(
            reference,
            self._collector.font(
                reference.object_id or (self._scope.key, name), value
            ),
        )

    # Metin nesnesi

    def _begin_text(self) -> None:
        if self._text is not None:
            self._report(ContentIssueKind.UNBALANCED_STATE)

        self._text = TextObject(self._collector.points)
        self._clips_with_text = False

    def _end_text(self) -> None:
        if self._text is None:
            self._report(ContentIssueKind.UNBALANCED_STATE)

        self._text = None
        self._state.is_clipped |= self._clips_with_text
        self._clips_with_text = False

    def _set_text_matrix(self, *values: float | None) -> None:
        if self._text is None:
            self._report(ContentIssueKind.UNBALANCED_STATE)
        else:
            self._text.set_matrix(None if None in values else Matrix(*values))

    def _move_line(self, x: float | None, y: float | None) -> None:
        if self._text is None:
            self._report(ContentIssueKind.UNBALANCED_STATE)
            return

        try:
            self._text.move_line(x, y)
        except DocumentValueError:
            self._report(ContentIssueKind.INVALID_GEOMETRY)
            self._text.set_matrix(None)

    def _move_line_with_leading(
        self, x: float | None, y: float | None
    ) -> None:
        self._state.leading = None if y is None else -y
        self._move_line(x, y)

    def _next_line(self) -> None:
        leading = self._state.leading
        self._move_line(0.0, None if leading is None else -leading)

    def _show_on_next_line(self, text: bytes | None) -> None:
        self._next_line()
        self._show(text)

    def _show_spaced(
        self,
        word_spacing: float | None,
        character_spacing: float | None,
        text: bytes | None,
    ) -> None:
        self._state.word_spacing = word_spacing
        self._state.character_spacing = character_spacing
        self._show_on_next_line(text)

    def _show(self, operand: Operand) -> None:
        try:
            glyphs = self._glyphs(operand)
        except UnplaceableTextError as error:
            if self._text is not None:
                self._text.lose_position()

            self._collector.add_unresolved_text(
                UnresolvedText(
                    self._current_source(),
                    self._common_reasons() | {error.reason},
                )
            )
        else:
            if not glyphs:
                return

            self._collector.add_glyphs(glyphs)

        # Çözülemeyen yazı da `ET` ile birlikte kırpma alanı olur.
        if self._state.rendering_mode in _CLIPPING_MODES:
            self._clips_with_text = True

    def _glyphs(self, operand: Operand) -> list[Glyph]:
        state = self._state
        selection = state.font
        font = None if selection is None else selection.font
        elements = read_elements(font, operand)

        if not elements:
            return []

        if self._text is None:
            self._report(ContentIssueKind.UNBALANCED_STATE)
            raise UnplaceableTextError(EditabilityReason.DAMAGED_CONTENT)

        style = self._style()

        if style is None:
            raise UnplaceableTextError(EditabilityReason.DAMAGED_CONTENT)

        if state.ctm is None or not self._text.is_placed:
            raise UnplaceableTextError(EditabilityReason.INVALID_GEOMETRY)

        return self._text.draw(
            TextRun(
                self._current_source(),
                style,
                font,
                state.ctm,
                self._common_reasons(),
            ),
            elements,
            self._collector.budget,
        )

    def _style(self) -> TextStyle | None:
        """Bir değer okunamadıysa None."""
        state = self._state
        values = (
            state.size,
            state.character_spacing,
            state.word_spacing,
            state.horizontal_scale,
            state.rise,
            state.rendering_mode,
        )

        if None in values or state.font is None:
            return None

        key = (
            *values,
            state.font.reference,
            state.fill_color,
            state.stroke_color,
            state.is_clipped,
        )

        # Art arda gelen komutların biçimi çoğunlukla aynıdır.
        if key != self._style_key:
            size, character_spacing, word_spacing, scale, rise, mode = values
            self._shown_style = self._collector.shared_style(
                TextStyle(
                    font=state.font.reference,
                    size=size,
                    fill_color=state.fill_color,
                    character_spacing=character_spacing,
                    word_spacing=word_spacing,
                    horizontal_scale=scale,
                    rise=rise,
                    rendering_mode=mode,
                    stroke_color=state.stroke_color,
                    is_clipped=state.is_clipped,
                )
            )
            self._style_key = key

        return self._shown_style

    def _common_reasons(self) -> frozenset[EditabilityReason]:
        state = self._state
        reasons = self._marks.reasons

        if self._is_doubtful:
            reasons |= {EditabilityReason.DAMAGED_CONTENT}

        if state.rendering_mode is not TextRenderingMode.FILL:
            reasons |= {EditabilityReason.UNSUPPORTED_TEXT_MODE}

        if state.font is None or isinstance(state.font.reference, Unresolved):
            reasons |= {EditabilityReason.UNSUPPORTED_FONT}

        return reasons

    # İşaretli içerik; işlenen değerleri çizimi etkilemez.

    def _begin_mark(self, operands: tuple[Operand, ...] | None) -> None:
        self._marks.push()

    def _begin_mark_with_properties(
        self, operands: tuple[Operand, ...] | None
    ) -> None:
        if operands is None or len(operands) != 2:
            self._report(ContentIssueKind.INVALID_OPERANDS)
            self._marks.push(UNREADABLE_MARK)
        else:
            self._marks.push(self._property_reasons(*operands))

    def _end_mark(self, operands: tuple[Operand, ...] | None) -> None:
        self._marks.pop()

    def _property_reasons(
        self, tag: Operand, name: Operand
    ) -> frozenset[EditabilityReason]:
        """`name`, `/Properties` içindeki addır; satır içi sözlükte None."""
        named = None

        if isinstance(name, str):
            entries = self._scope.category(_PROPERTIES)
            named = None if entries is None else entries.get(name)

        if tag == _OPTIONAL_CONTENT_TAG:
            # Katman yalnızca adıyla verilebilir.
            is_visible = self._collector.layers.is_visible(named)
            return NO_REASONS if is_visible else HIDDEN_LAYER

        properties = (
            read_mark_properties(named)
            if isinstance(named, Dictionary)
            else self._instruction.properties
        )

        if properties is None:
            return UNREADABLE_MARK

        reasons = (
            ALTERNATE_TEXT if properties.has_alternate_text else NO_REASONS
        )

        if properties.mcid is not None:
            reasons |= self._collector.structure.content_reasons(
                self._container, properties.mcid
            )

        return reasons

    def _object_reasons(self, value: Stream) -> frozenset[EditabilityReason]:
        """Açık işaretler ve nesnenin kendi katmanı."""
        reasons = self._marks.reasons

        if "/OC" in value and not self._collector.layers.is_visible(
            value.get("/OC")
        ):
            reasons |= HIDDEN_LAYER

        return reasons

    def _form_reasons(self, form: Stream) -> frozenset[EditabilityReason]:
        """Formun içindeki her harfi etkileyen işaret, katman ve etiket."""
        reasons = self._object_reasons(form)

        if "/StructParent" in form:
            reasons |= self._collector.structure.object_reasons(form)

        return reasons

    # Görseller ve formlar

    def _draw_inline_image(self, operands: tuple[()] | None) -> None:
        if operands is None:
            # Bundan sonraki komutlar görselin verisinden okunmuş olabilir.
            self._report(ContentIssueKind.DAMAGED_CONTENT)
            self._is_doubtful = True

        self._draw_image(None)

    def _draw_object(self, name: str | None) -> None:
        if name is None:
            return

        found = self._scope.find(ResourceCategory.XOBJECT, name)

        if found is None:
            self._report(ContentIssueKind.MISSING_RESOURCE)
            return

        reference, value = found
        subtype = (
            value.get("/Subtype") if isinstance(value, Stream) else None
        )

        if subtype == Name.Image:
            self._draw_image(reference, self._object_reasons(value))
        elif subtype == Name.Form:
            self._draw_form(reference, value)
        else:
            self._report(ContentIssueKind.UNSUPPORTED_XOBJECT)

    def _draw_image(
        self,
        reference: ResourceReference | None,
        reasons: frozenset[EditabilityReason] | None = None,
    ) -> None:
        if self._state.ctm is None:
            self._report(ContentIssueKind.INVALID_GEOMETRY)
            return

        self._collector.add_image(
            ImageOccurrence(
                self._current_source(),
                reference,
                self._state.ctm,
                self._state.is_clipped,
                self._is_doubtful,
                (self._marks.reasons if reasons is None else reasons)
                & HIDDEN_LAYER,
                self._state.is_blended,
                self._state.has_soft_mask,
                self._state.fill_color,
            )
        )

    def _draw_form(self, reference: ResourceReference, form: Stream) -> None:
        if form.objgen in self._active_forms:
            self._report(ContentIssueKind.CYCLIC_FORM)
            return

        matrix = self._form_matrix(form)

        if matrix is None:
            self._report(ContentIssueKind.INVALID_GEOMETRY)
            return

        collector = self._collector
        occurrence = FormOccurrence(
            self._current_source(), reference, matrix, self._is_doubtful
        )
        path = occurrence.content_path
        collector.budget.ensure_depth("form_depth", len(path))
        collector.add_form(occurrence)
        decoded = collector.decoded(form)

        if decoded.is_damaged:
            self._report(ContentIssueKind.DAMAGED_CONTENT)

        state = copy(self._state)
        state.ctm = matrix
        # İçerik formun `/BBox` alanına kırpılır.
        state.is_clipped = True

        if "/Group" in form:
            state.enter_group()

        scope = form_scope(self._scope, collector.page, path, form)
        # Sözlüğü olmayan form başka bir formun içindeyse standart sayfanın,
        # görüntüleyiciler dıştaki formun kaynaklarını kullanır.
        is_ambiguous = scope is self._scope and bool(scope.owner)

        ContentInterpreter(
            collector,
            scope,
            state,
            form,
            marks=self._form_reasons(form),
            form_path=path,
            active_forms=self._active_forms | {form.objgen},
            is_doubtful=(
                self._is_doubtful or decoded.is_damaged or is_ambiguous
            ),
        ).run(ContentStreams([decoded.data]))

    def _form_matrix(self, form: Stream) -> Matrix | None:
        if self._state.ctm is None:
            return None

        value = form.get("/Matrix")

        if value is None:
            return self._state.ctm

        try:
            return (
                Matrix(*(float(item) for item in Array(value)))
                @ self._state.ctm
            )
        except PDF_READ_ERRORS:
            return None

    def _enter_compatibility(self) -> None:
        self._compatibility_depth += 1

    def _leave_compatibility(self) -> None:
        self._compatibility_depth = max(0, self._compatibility_depth - 1)


def _device_color(paint: str, space: ColorSpace) -> Callable[..., None]:
    def handler(
        interpreter: ContentInterpreter, *components: float | None
    ) -> None:
        interpreter._set_device_color(paint, space, components)

    return handler


def _color_space(paint: str) -> Callable[..., None]:
    def handler(interpreter: ContentInterpreter, name: str | None) -> None:
        interpreter._set_color_space(paint, name)

    return handler


def _color(paint: str) -> Callable[..., None]:
    def handler(
        interpreter: ContentInterpreter, operands: tuple[Operand, ...] | None
    ) -> None:
        interpreter._set_color(paint, operands)

    return handler


_I = ContentInterpreter
_FILL, _STROKE = "fill", "stroke"
_NUMBER, _NAME, _STRING, _ARRAY = float, str, bytes, tuple
_MATRIX = (_NUMBER,) * 6
# İşlecin uygulayıcısı ve işlenenlerinin türleri. Türler uymazsa uygulayıcı
# hepsini None alır ve değiştirdiği durumu "bilinmiyor" yapar. İmzası None
# olan işleç, işlenenlerini kendisi denetler.
_OPERATORS: dict[str, tuple[Callable[..., None], tuple | None]] = {
    "BMC": (_I._begin_mark, None),
    "BDC": (_I._begin_mark_with_properties, None),
    "EMC": (_I._end_mark, None),
    "q": (_I._save, ()),
    "Q": (_I._restore, ()),
    "cm": (_I._transform, _MATRIX),
    "gs": (_I._apply_parameters, (_NAME,)),
    "W": (_I._clip, ()),
    "W*": (_I._clip, ()),
    "g": (_device_color(_FILL, ColorSpace.GRAY), (_NUMBER,)),
    "G": (_device_color(_STROKE, ColorSpace.GRAY), (_NUMBER,)),
    "rg": (_device_color(_FILL, ColorSpace.RGB), (_NUMBER,) * 3),
    "RG": (_device_color(_STROKE, ColorSpace.RGB), (_NUMBER,) * 3),
    "k": (_device_color(_FILL, ColorSpace.CMYK), (_NUMBER,) * 4),
    "K": (_device_color(_STROKE, ColorSpace.CMYK), (_NUMBER,) * 4),
    "cs": (_color_space(_FILL), (_NAME,)),
    "CS": (_color_space(_STROKE), (_NAME,)),
    "sc": (_color(_FILL), None),
    "scn": (_color(_FILL), None),
    "SC": (_color(_STROKE), None),
    "SCN": (_color(_STROKE), None),
    "Tc": (_I._set_character_spacing, (_NUMBER,)),
    "Tw": (_I._set_word_spacing, (_NUMBER,)),
    "Tz": (_I._set_horizontal_scale, (_NUMBER,)),
    "TL": (_I._set_leading, (_NUMBER,)),
    "Ts": (_I._set_rise, (_NUMBER,)),
    "Tr": (_I._set_rendering_mode, (_NUMBER,)),
    "Tf": (_I._set_font, (_NAME, _NUMBER)),
    "BT": (_I._begin_text, ()),
    "ET": (_I._end_text, ()),
    "Tm": (_I._set_text_matrix, _MATRIX),
    "Td": (_I._move_line, (_NUMBER, _NUMBER)),
    "TD": (_I._move_line_with_leading, (_NUMBER, _NUMBER)),
    "T*": (_I._next_line, ()),
    "Tj": (_I._show, (_STRING,)),
    "TJ": (_I._show, (_ARRAY,)),
    "'": (_I._show_on_next_line, (_STRING,)),
    '"': (_I._show_spaced, (_NUMBER, _NUMBER, _STRING)),
    "Do": (_I._draw_object, (_NAME,)),
    INLINE_IMAGE: (_I._draw_inline_image, None),
    "BX": (_I._enter_compatibility, ()),
    "EX": (_I._leave_compatibility, ()),
}
