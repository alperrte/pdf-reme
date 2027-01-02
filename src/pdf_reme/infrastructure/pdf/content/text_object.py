"""`BT … ET` arasındaki matrisler ve harflerin yeri (ISO 32000-1, 9.4)."""

from collections.abc import Iterable, Iterator
from typing import NamedTuple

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
# Aynı yazı tipinde farklı ilerleme azdır; bozuk sayfada sınırsız birikmez.
_MAX_ADVANCES = 4_096

# `TJ` dizisinin bir elemanı: sırası ve ya ayarı ya da karakterleri.
# Karakterler bir kez okunabilir.
Element = tuple[int, float | Iterator[Character]]
# Harfin bir kenarı: alt ve üst nokta.
Edge = tuple[Point, Point]


class UnplaceableTextError(Exception):
    """Komutun harfleri veya yerleri kesin hesaplanamıyor."""

    def __init__(self, reason: EditabilityReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


class TextRun(NamedTuple):
    """Tek bir yazma komutunun harflerinde ortak olan her şey."""

    source: SourceReference
    style: TextStyle
    font: Font
    ctm: Matrix
    reasons: frozenset[EditabilityReason]


class SharedPoints:
    """Komşu harflerin ortak noktaları. Her harfi ayrı komutla yazılmış
    sayfada da bir kenar iki kez, aynı ilerleme binlerce kez tutulmaz."""

    def __init__(self) -> None:
        self._edge: Edge | None = None
        self._baseline: Point | None = None
        self._advances: dict[tuple[float, float], Point] = {}

    def edge(
        self, bottom_x: float, bottom_y: float, top_x: float, top_y: float
    ) -> Edge:
        if self._edge is not None:
            bottom, top = self._edge

            if bottom.y == bottom_y and top.y == top_y:
                if bottom.x == bottom_x and top.x == top_x:
                    return self._edge

                bottom_y, top_y = bottom.y, top.y

        self._edge = Point(bottom_x, bottom_y), Point(top_x, top_y)

        return self._edge

    def origin(self, x: float, y: float) -> Point:
        if self._baseline is not None and self._baseline.y == y:
            y = self._baseline.y

        self._baseline = Point(x, y)

        return self._baseline

    def advance(self, x: float, y: float) -> Point:
        vector = self._advances.get((x, y))

        if vector is None:
            if len(self._advances) == _MAX_ADVANCES:
                self._advances.clear()

            vector = self._advances[x, y] = Point(x, y)

        return vector


class TextObject:
    """Bilinmeyen matris None'dır. Satır matrisi, harflerin genişliğine bağlı
    olmadığından çözülemeyen bir yazıdan sonra da bilinir."""

    def __init__(self, points: SharedPoints) -> None:
        self._points = points
        self._matrix: Matrix | None = Matrix.identity()
        self._line_matrix: Matrix | None = self._matrix

    @property
    def is_placed(self) -> bool:
        return self._matrix is not None

    def set_matrix(self, matrix: Matrix | None) -> None:
        self._matrix = self._line_matrix = matrix

    def move_line(self, x: float | None, y: float | None) -> None:
        matrix = self._line_matrix
        self.set_matrix(
            None
            if matrix is None or x is None or y is None
            else matrix.moved(x, y)
        )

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
            # Fontu okunamayan yazıda yalnızca ayarlar bulunur; harf yoktur.
            placement = (
                _Placement(run, self._matrix @ run.ctm, self._points)
                if isinstance(run.font, Font)
                else None
            )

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

            self._matrix = self._matrix.moved(pen, 0.0)
        except (DocumentValueError, OverflowError) as error:
            raise UnplaceableTextError(
                EditabilityReason.INVALID_GEOMETRY
            ) from error

        return glyphs


class _Placement:
    """Metin uzayından sayfaya."""

    def __init__(
        self, run: TextRun, matrix: Matrix, points: SharedPoints
    ) -> None:
        style = run.style
        self._run = run
        self._matrix = matrix
        self._points = points
        self._bottom = run.font.descent * style.size + style.rise
        self._top = run.font.ascent * style.size + style.rise
        self._rise = style.rise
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
        run, matrix, rise = self._run, self._matrix, self._rise
        bottom_left, top_left = self._edge_at(start)
        bottom_right, top_right = self._edge_at(start + width)

        return Glyph(
            source=run.source,
            element=element,
            offset=offset,
            code=character.code,
            text=character.text,
            style=run.style,
            origin=self._points.origin(
                matrix.a * start + matrix.c * rise + matrix.e,
                matrix.b * start + matrix.d * rise + matrix.f,
            ),
            advance=self._points.advance(
                matrix.a * advance, matrix.b * advance
            ),
            quad=Quad(bottom_left, bottom_right, top_right, top_left),
            reasons=self._all_reasons(character.reasons),
        )

    def _edge_at(self, x: float) -> Edge:
        matrix, bottom, top = self._matrix, self._bottom, self._top

        return self._points.edge(
            matrix.a * x + matrix.c * bottom + matrix.e,
            matrix.b * x + matrix.d * bottom + matrix.f,
            matrix.a * x + matrix.c * top + matrix.e,
            matrix.b * x + matrix.d * top + matrix.f,
        )

    def _all_reasons(
        self, reasons: frozenset[EditabilityReason]
    ) -> frozenset[EditabilityReason]:
        combined = self._reasons.get(reasons)

        if combined is None:
            combined = reasons | self._run_reasons
            self._reasons[reasons] = combined

        return combined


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
