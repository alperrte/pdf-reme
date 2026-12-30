"""`BT … ET` arasındaki matrisler ve harflerin yeri (ISO 32000-1, 9.4)."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Matrix, Point, Quad
from pdf_reme.domain.document.source import SourceReference
from pdf_reme.domain.document.text import Glyph, TextStyle
from pdf_reme.domain.document.values import DocumentValueError
from pdf_reme.infrastructure.pdf.content.budget import ContentBudget
from pdf_reme.infrastructure.pdf.content.instructions import Operand
from pdf_reme.infrastructure.pdf.fonts.font_reader import Character, Font

# `TJ` sayıları metin uzayının binde biridir.
_ADJUSTMENT_UNIT = 1000

# `TJ` dizisinin bir elemanı: sırası ve ya ayarı ya da karakterleri.
# Karakterler bir kez okunabilir.
Element = tuple[int, float | Iterator[Character]]


class UnplaceableTextError(Exception):
    """Komutun harfleri veya yerleri kesin hesaplanamıyor."""

    def __init__(self, reason: EditabilityReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class TextRun:
    """Tek bir yazma komutunun harflerinde ortak olan her şey."""

    source: SourceReference
    style: TextStyle
    font: Font
    ctm: Matrix
    reasons: frozenset[EditabilityReason]


class TextObject:
    """Bilinmeyen matris None'dır. Satır matrisi, harflerin genişliğine bağlı
    olmadığından çözülemeyen bir yazıdan sonra da bilinir."""

    def __init__(self) -> None:
        self._matrix: Matrix | None = Matrix.identity()
        self._line_matrix: Matrix | None = self._matrix

    @property
    def is_placed(self) -> bool:
        return self._matrix is not None

    def set_matrix(self, matrix: Matrix | None) -> None:
        self._matrix = self._line_matrix = matrix

    def move_line(self, x: float | None, y: float | None) -> None:
        self.set_matrix(_translated(self._line_matrix, x, y))

    def lose_position(self) -> None:
        """Yazının ne kadar ilerlediği bilinmiyor."""
        self._matrix = None

    def draw(
        self, run: TextRun, elements: Iterable[Element], budget: ContentBudget
    ) -> list[Glyph]:
        """Harfleri yerleştirir ve metin matrisini ilerletir. Bir harfin yeri
        bile hesaplanamazsa hiçbiri verilmez: UnplaceableTextError."""
        style = run.style
        scale = style.horizontal_scale
        glyphs: list[Glyph] = []
        pen = 0.0

        try:
            placement = _Placement(run, self._matrix @ run.ctm)

            for index, content in elements:
                if isinstance(content, float):
                    budget.work()
                    pen -= content / _ADJUSTMENT_UNIT * style.size * scale
                    continue

                offset = 0

                for character in content:
                    budget.spend("objects")

                    if character.width is None:
                        raise UnplaceableTextError(
                            EditabilityReason.UNSUPPORTED_FONT
                        )

                    width = character.width * style.size
                    spacing = style.character_spacing

                    if character.is_word_space:
                        spacing += style.word_spacing

                    advance = (width + spacing) * scale
                    glyphs.append(
                        placement.glyph(
                            character, index, offset, pen, width * scale, advance
                        )
                    )
                    pen += advance
                    offset += len(character.code)

            self._matrix = _translated(self._matrix, pen, 0.0)
        except (DocumentValueError, OverflowError) as error:
            raise UnplaceableTextError(
                EditabilityReason.INVALID_GEOMETRY
            ) from error

        return glyphs


class _Placement:
    """Metin uzayından sayfaya. Kenar noktaları komşu harflerle
    paylaşılır."""

    def __init__(self, run: TextRun, matrix: Matrix) -> None:
        style = run.style
        self._run = run
        self._matrix = matrix
        self._bottom = run.font.descent * style.size + style.rise
        self._top = run.font.ascent * style.size + style.rise
        self._rise = style.rise
        self._edge_x: float | None = None
        self._edge: tuple[Point, Point] | None = None
        self._advances: dict[float, Point] = {}
        self._run_reasons = run.reasons

        if not (
            (matrix.a * matrix.d - matrix.b * matrix.c)
            * style.size
            * style.horizontal_scale
        ):
            # Yazı tek bir çizgiye veya noktaya eziliyor.
            self._run_reasons |= {EditabilityReason.INVALID_GEOMETRY}

        self._reasons: dict[
            frozenset[EditabilityReason], frozenset[EditabilityReason]
        ] = {}

    def glyph(
        self,
        character: Character,
        element: int,
        offset: int,
        start: float,
        width: float,
        advance: float,
    ) -> Glyph:
        bottom_left, top_left = self._edge_at(start)
        bottom_right, top_right = self._edge_at(start + width)

        return Glyph(
            source=self._run.source,
            element=element,
            offset=offset,
            code=character.code,
            text=character.text,
            style=self._run.style,
            origin=self._point(start, self._rise),
            advance=self._vector(advance),
            quad=Quad(bottom_left, bottom_right, top_right, top_left),
            reasons=self._all_reasons(character.reasons),
        )

    def _edge_at(self, x: float) -> tuple[Point, Point]:
        if x != self._edge_x:
            self._edge = (
                self._point(x, self._bottom),
                self._point(x, self._top),
            )
            self._edge_x = x

        return self._edge

    def _point(self, x: float, y: float) -> Point:
        matrix = self._matrix

        return Point(
            matrix.a * x + matrix.c * y + matrix.e,
            matrix.b * x + matrix.d * y + matrix.f,
        )

    def _vector(self, advance: float) -> Point:
        vector = self._advances.get(advance)

        if vector is None:
            vector = Point(self._matrix.a * advance, self._matrix.b * advance)
            self._advances[advance] = vector

        return vector

    def _all_reasons(
        self, reasons: frozenset[EditabilityReason]
    ) -> frozenset[EditabilityReason]:
        combined = self._reasons.get(reasons)

        if combined is None:
            combined = reasons | self._run_reasons
            self._reasons[reasons] = combined

        return combined


def _translated(
    matrix: Matrix | None, x: float | None, y: float | None
) -> Matrix | None:
    if matrix is None or x is None or y is None:
        return None

    return Matrix.translation(x, y) @ matrix


def read_elements(
    font: Font | EditabilityReason | None, operand: Operand
) -> list[Element]:
    """`Tj` metni veya `TJ` dizisi. Yalnızca ayar içeren dizi fontsuz da
    geçerlidir."""
    elements: list[Element] = []

    for index, item in enumerate(
        operand if isinstance(operand, tuple) else (operand,)
    ):
        if isinstance(item, float):
            elements.append((index, item))
        elif not isinstance(item, bytes):
            raise UnplaceableTextError(EditabilityReason.DAMAGED_CONTENT)
        elif item:
            elements.append((index, _characters(font, item)))

    return elements


def _characters(
    font: Font | EditabilityReason | None, data: bytes
) -> Iterator[Character]:
    if not isinstance(font, Font):
        raise UnplaceableTextError(font or EditabilityReason.UNSUPPORTED_FONT)

    characters = font.characters(data)

    if characters is None:
        raise UnplaceableTextError(EditabilityReason.UNKNOWN_CHARACTER)

    return characters
