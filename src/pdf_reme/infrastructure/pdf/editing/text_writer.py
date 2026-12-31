"""Seçilen metnin gerçek içerik akışında değiştirilmesi veya silinmesi.

Yalnızca seçilen komutların baytları değişir. Sonucun doğru göründüğünü bu
modül bilemez; yazılan sayfa ayrıca denetlenir."""

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from itertools import chain, groupby
from math import hypot

from pikepdf import Object

from pdf_reme.application.editing.new_text import SelectedStyle, TextFormat
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.selection import glyph_key
from pdf_reme.domain.document.source import (
    ResourceCategory,
    ResourceReference,
    SourceReference,
)
from pdf_reme.domain.document.text import (
    Glyph,
    TextRenderingMode,
    TextStyle,
    Unresolved,
)
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.editing.scope_writer import ContentScope
from pdf_reme.infrastructure.pdf.editing.styled_fonts import (
    family_of,
    restyled,
    substitute_styled,
)
from pdf_reme.infrastructure.pdf.editing.text_command import (
    Appearance,
    TextCommand,
    TextPart,
    advance,
    number,
)
from pdf_reme.infrastructure.pdf.editing.working_document import (
    WorkingDocument,
)
from pdf_reme.infrastructure.pdf.fonts.font_reader import (
    Character,
    Font,
    read_font,
)
from pdf_reme.infrastructure.pdf.fonts.font_style import FontStyle
from pdf_reme.infrastructure.pdf.fonts.substitution import (
    SubstituteRun,
    is_simple,
    loses_italic,
)

_FONT_PREFIX = "PR"
# Dolgu rengiyle boyanan yazı; öbürlerinde renk değişikliği görünmez.
_FILLED_MODES = frozenset(
    {
        TextRenderingMode.FILL,
        TextRenderingMode.FILL_STROKE,
        TextRenderingMode.FILL_CLIP,
        TextRenderingMode.FILL_STROKE_CLIP,
    }
)


@dataclass(frozen=True, slots=True)
class WrittenText:
    original_font: str
    substitute_fonts: tuple[str, ...]
    lost_italic: bool
    # Yazı boyutuna oranla.
    old_width: float
    new_width: float
    moved_following_text: bool


@dataclass(frozen=True, slots=True)
class _NewText:
    parts: tuple[TextPart, ...] = ()
    font_names: tuple[str, ...] = ()

    @property
    def width(self) -> float:
        return sum(part.width for part in self.parts)


def write_text(
    document: WorkingDocument,
    content: PageContent,
    glyphs: Sequence[Glyph],
    text: str,
    policy: FontPolicy,
    check_cancelled: Callable[[], None],
    format: TextFormat | None = None,
) -> WrittenText:
    """Okuma sırasındaki `glyphs` yerine `text`; boşsa seçim silinir. `format`
    yeni metnin biçimidir; verilmeyen özellik seçimin ilk harfinden alınır.
    Seçim düzenlenebilir olmalıdır. Hata verirse sayfa değişmemiştir."""
    return _TextWriter(
        document, content, glyphs, ContentBudget(ContentLimits(), check_cancelled)
    ).write(text, policy, format or TextFormat())


def describe_text(
    document: WorkingDocument, content: PageContent, glyphs: Sequence[Glyph]
) -> tuple[SelectedStyle, tuple[int, ...]]:
    """Seçimin ilk harfinin görünüşü ve seçimin eni değişince kayacak
    harflerin içerikteki yerleri."""
    budget = ContentBudget(ContentLimits(), lambda: None)

    return _TextWriter(document, content, glyphs, budget).describe()


class _TextWriter:
    def __init__(
        self,
        document: WorkingDocument,
        content: PageContent,
        glyphs: Sequence[Glyph],
        budget: ContentBudget,
    ) -> None:
        self._document = document
        self._content = content
        self._budget = budget
        self._scope = ContentScope(
            document, content, glyphs[0].source.form_path
        )
        self._fonts: dict[ResourceReference, Font] = {}
        self._new_fonts: dict[str, Object] = {}
        by_source: dict[SourceReference, list[Glyph]] = {}

        for glyph in glyphs:
            by_source.setdefault(glyph.source, []).append(glyph)

        self._groups = tuple(by_source.values())

    def describe(self) -> tuple[SelectedStyle, tuple[int, ...]]:
        glyph, first = self._groups[0][0], self._command(self._groups[0])
        font, color = self._font(glyph), glyph.style.fill_color

        return SelectedStyle(
            font.style.name,
            family_of(font.style),
            _visible_size(glyph, font),
            None if isinstance(color, Unresolved) else color,
            font.style.is_bold,
            font.style.is_italic,
        ), tuple(
            index
            for index, other in enumerate(self._content.glyphs)
            if other.source == glyph.source and first.moves(other)
        )

    def write(
        self, text: str, policy: FontPolicy, format: TextFormat
    ) -> WrittenText:
        commands = [self._command(group) for group in self._groups]
        widths = [
            command.width(map(self._advance, group))
            for command, group in zip(commands, self._groups, strict=True)
        ]
        first = commands[0]
        glyph = self._groups[0][0]
        style = self._font(glyph).style
        target, appearance = None, Appearance()

        if text:
            target = restyled(style, format)
            appearance = self._appearance(glyph, format)

        new = self._new_text(text, policy, target, appearance.size, format)
        self._scope.write(
            [
                first.replaced(new.parts, widths[0], appearance),
                *(
                    command.removed(width)
                    for command, width in zip(
                        commands[1:], widths[1:], strict=True
                    )
                ),
            ],
            {ResourceCategory.FONT: self._new_fonts},
        )
        scale = first.style.size * first.style.horizontal_scale

        return WrittenText(
            style.name,
            new.font_names,
            bool(new.font_names) and loses_italic(text, target or style),
            sum(widths) / scale,
            new.width / scale,
            first.has_continuation and new.width != widths[0],
        )

    def _command(self, group: Sequence[Glyph]) -> TextCommand:
        return TextCommand(
            group,
            self._scope.source_bytes,
            self._budget,
            # Yeni metin yalnızca ilk komuta yazılır.
            self._following(group) if group is self._groups[0] else (),
        )

    def _following(
        self, group: Sequence[Glyph]
    ) -> list[tuple[Glyph, Character]]:
        """Seçimin görünen son harfi ve komutta ondan sonra gelenler. Yalnız
        boşluk seçilmişse boş."""
        visible = [
            glyph_key(glyph)
            for glyph in group
            if not isinstance(glyph.text, str) or not glyph.text.isspace()
        ]

        if not visible:
            return []

        last = max(visible)

        return [
            (glyph, self._character(glyph))
            for glyph in self._content.glyphs
            if glyph.source == group[0].source and glyph_key(glyph) >= last
        ]

    def _advance(self, glyph: Glyph) -> float:
        character = self._character(glyph)

        return advance(
            glyph.style,
            character.width,
            is_word_space=character.is_word_space,
        )

    def _character(self, glyph: Glyph) -> Character:
        (character,) = self._font(glyph).characters(glyph.code)

        return character

    def _font(self, glyph: Glyph) -> Font:
        reference = glyph.style.font

        if reference not in self._fonts:
            value = self._scope.find(reference)
            font = value and read_font(value, self._budget)

            if not isinstance(font, Font):
                raise EditRefusedError(EditabilityReason.UNSUPPORTED_FONT)

            self._fonts[reference] = font

        return self._fonts[reference]

    def _appearance(self, glyph: Glyph, format: TextFormat) -> Appearance:
        size, color, restore = None, b"", b""

        if format.size is not None:
            # Yazı matrisi ölçekliyse `Tf` boyutu görünen boyut değildir.
            size = (
                glyph.style.size
                * format.size
                / _visible_size(glyph, self._font(glyph))
            )

        if format.color is not None:
            if glyph.style.rendering_mode not in _FILLED_MODES:
                raise EditRefusedError(EditabilityReason.UNSUPPORTED_TEXT_MODE)

            operators = (
                None
                if isinstance(glyph.style.fill_color, Unresolved)
                else self._scope.fill_operators(
                    glyph.source.instruction, self._budget
                )
            )

            if operators is None:
                raise EditRefusedError(EditRefusalReason.UNRESTORABLE_COLOR)

            color = b"%s rg" % b" ".join(map(number, format.color.components))
            restore = b" ".join(operators)

        return Appearance(size, color, restore)

    def _new_text(
        self,
        text: str,
        policy: FontPolicy,
        target: FontStyle | None,
        size: float | None,
        format: TextFormat,
    ) -> _NewText:
        """`target`: yazı tipinin değişmesi isteniyorsa yenisinin görünüşü."""
        if not text:
            return _NewText()

        glyph = self._groups[0][0]

        if target is None:
            parts = self._original_parts(text, glyph, size)

            if parts is not None:
                if not all(map(is_simple, text)):
                    raise EditRefusedError(EditabilityReason.COMPLEX_SCRIPT)

                return _NewText(parts)

        if policy is FontPolicy.KEEP_ORIGINAL:
            raise EditRefusedError(EditRefusalReason.FONT_CHANGE_REQUIRED)

        # Yarısı özgün, yarısı yedek fontla yazılmış kelime çirkin durur;
        # yeni metnin tamamı yedek fontla yazılır.
        runs = substitute_styled(
            text,
            target or self._font(glyph).style,
            requires_bold=format.is_bold is True,
        )

        return self._substituted(runs, _sized(glyph.style, size))

    def _original_parts(
        self, text: str, first: Glyph, size: float | None
    ) -> tuple[TextPart, ...] | None:
        """Metnin, seçimin kendi fontlarıyla yazılmış hali. İlk harfin
        fontunda bulunmayan harf, seçimde başka fontla yazılmışsa ("₺" gibi)
        o fontla kalır. Kanıtlanamayan harf varsa None."""
        font, codes = self._font(first), self._seen_codes(first.style.font)
        characters = font.encode(text, *codes)

        if characters is not None:
            return (_part(characters, _sized(first.style, size)),)

        others = {
            glyph.text: glyph
            for group in self._groups
            for glyph in group
            if replace(glyph.style, font=first.style.font) == first.style
            and glyph.text in text
            and font.encode(glyph.text, *codes) is None
        }
        parts = []

        for other, run in groupby(text, others.get):
            source = other or first
            characters = self._font(source).encode(
                "".join(run), *self._seen_codes(source.style.font)
            )

            if characters is None:
                return None

            style = _sized(source.style, size)
            parts.append(_part(characters, style, source.style.font.name))

        return tuple(parts)

    def _seen_codes(
        self, reference: ResourceReference
    ) -> tuple[list[bytes], frozenset[bytes]]:
        """Sayfada bu fontla yazılmış ve okunabilmiş kodlar, seçimdekiler ve
        sık geçenler önce; ardından yalnızca seçimdekiler."""
        counts = Counter(_codes(self._content.glyphs, reference))
        selected = frozenset(
            _codes(chain.from_iterable(self._groups), reference)
        )

        return (
            sorted(
                counts, key=lambda code: (code not in selected, -counts[code])
            ),
            selected,
        )

    def _substituted(
        self, runs: Sequence[SubstituteRun], style: TextStyle
    ) -> _NewText:
        characters: dict[object, dict[int, str]] = {}

        for run in runs:
            characters.setdefault(run.font, {}).update(run.glyphs)

        names = dict(
            zip(
                characters,
                self._scope.new_names(ResourceCategory.FONT, _FONT_PREFIX),
                strict=False,
            )
        )
        self._new_fonts = {
            name: self._document.new_font(used, characters[used])
            for used, name in names.items()
        }

        return _NewText(
            tuple(
                TextPart(
                    b"".join(
                        index.to_bytes(2, "big") for index, _ in run.glyphs
                    ),
                    advance(style, run.width, is_word_space=False)
                    # `advance` aralığı bir kez ekler; dizide harf başınadır.
                    + (len(run.glyphs) - 1)
                    * style.character_spacing
                    * style.horizontal_scale,
                    names[run.font],
                )
                for run in runs
            ),
            tuple(used.name for used in characters),
        )


def _sized(style: TextStyle, size: float | None) -> TextStyle:
    return style if size is None else replace(style, size=size)


def _visible_size(glyph: Glyph, font: Font) -> float:
    """Harf kutusunun yazı yönüne dik yüksekliğinden bulunur."""
    quad = glyph.quad
    along_x = quad.bottom_right.x - quad.bottom_left.x
    along_y = quad.bottom_right.y - quad.bottom_left.y
    up_x = quad.top_left.x - quad.bottom_left.x
    up_y = quad.top_left.y - quad.bottom_left.y
    width = hypot(along_x, along_y)
    height = font.ascent - font.descent
    area = abs(along_x * up_y - along_y * up_x)

    if not (area and height):
        raise EditRefusedError(EditRefusalReason.TOO_SMALL_TO_VERIFY)

    return area / width / height


def _part(
    characters: Sequence[Character],
    style: TextStyle,
    font_name: str | None = None,
) -> TextPart:
    return TextPart(
        b"".join(item.code for item in characters),
        sum(
            advance(style, item.width, is_word_space=item.is_word_space)
            for item in characters
        ),
        font_name,
    )


def _codes(
    glyphs: Iterable[Glyph], reference: ResourceReference
) -> Iterator[bytes]:
    return (
        glyph.code
        for glyph in glyphs
        if isinstance(glyph.text, str)
        and not glyph.reasons
        and _is_same_font(glyph.style.font, reference)
    )


def _is_same_font(first: object, second: ResourceReference) -> bool:
    return first == second or (
        isinstance(first, ResourceReference)
        and first.object_id is not None
        and first.object_id == second.object_id
    )
