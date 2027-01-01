"""Görselin kendi bloğunun dışındaki kırpma alanları.

Sayfaya veya forma aittirler ve görselle birlikte taşınmazlar. Görselin bir
bölümünü gizliyorlarsa kopyası ve göründüğü hâli o bölümü açığa çıkarırdı."""

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from pdf_reme.domain.document.geometry import Box, Matrix, Point, Quad
from pdf_reme.domain.document.occurrences import (
    FormOccurrence,
    ImageOccurrence,
)
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.values import DocumentValueError
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.instructions import (
    Instruction,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.editing.image_block import (
    CLIPS,
    CONCAT,
    END_PATH,
    PATH_OPERATORS,
    RESTORE,
    SAVE,
    polygon,
)
from pdf_reme.infrastructure.pdf.editing.scope_writer import ContentScope
from pdf_reme.infrastructure.pdf.editing.working_document import (
    WorkingDocument,
)

_PATH_ENDS = frozenset(
    {END_PATH, "S", "s", "f", "F", "f*", "B", "B*", "b", "b*"}
)
_TEXT_MODE, _END_TEXT, _FIRST_CLIPPING_MODE = "Tr", "ET", 4
# Gözle görülmeyen, çoğunlukla yuvarlamadan doğan taşma (punto).
_TOLERANCE = 0.5

_Polygon = tuple[Point, ...] | None


@dataclass(slots=True)
class _State:
    matrix: Matrix | None = field(default_factory=Matrix.identity)
    # Alanı bilinmeyen yol None'dır.
    clips: tuple[_Polygon, ...] = ()
    clips_text: bool = False


def is_cut(
    document: WorkingDocument,
    content: PageContent,
    image: ImageOccurrence,
    visible: Quad,
    check_cancelled: Callable[[], None],
) -> bool:
    """`visible`: görselin kendi kırpması uygulanmış yeri. Kendi kırpma yolları
    onu zaten kapsar."""
    if not image.is_clipped:
        return False

    forms = {form.content_path: form for form in content.forms}
    path = image.source.form_path
    command, matrix = image.source, image.matrix

    while True:
        clips = _clips(
            ContentScope(document, content, path).streams,
            command.instruction,
            matrix,
            check_cancelled,
        )

        if not all(_covers(clip, visible) for clip in clips):
            return True

        if not path:
            return False

        form = forms[path]
        frame = _frame(document, form)
        outer = command_matrix(document, form)

        if frame is None or outer is None or not _covers(frame, visible):
            return True

        command, matrix, path = form.source, outer, form.source.form_path


def command_matrix(
    document: WorkingDocument, form: FormOccurrence
) -> Matrix | None:
    """`FormOccurrence.matrix`, formun kendi `/Matrix` değerini de içerir."""
    own = document.resource(form.resource).get("/Matrix")

    try:
        return (
            form.matrix
            if own is None
            else Matrix(*map(float, own)).inverse() @ form.matrix
        )
    except (DocumentValueError, TypeError, ValueError):
        return None


def _frame(document: WorkingDocument, form: FormOccurrence) -> _Polygon:
    try:
        box = document.resource(form.resource).get("/BBox")
        left, bottom, right, top = map(float, box)

        return (
            Box(
                min(left, right),
                min(bottom, top),
                max(left, right),
                max(bottom, top),
            )
            .transformed(form.matrix)
            .corners
        )
    except (DocumentValueError, TypeError, ValueError):
        return None


def _clips(
    streams: ContentStreams,
    wanted: int,
    matrix: Matrix,
    check_cancelled: Callable[[], None],
) -> tuple[_Polygon, ...]:
    """`wanted` komutunda geçerli alanlar, kullanıcı uzayında. `matrix` bu
    komutunkidir."""
    scanner = _ClipScanner(wanted)
    read_instructions(
        streams, scanner.handle, ContentBudget(ContentLimits(), check_cancelled)
    )
    found = scanner.found

    if found is None or found.matrix is None:
        return (None,)

    try:
        to_user = found.matrix.inverse() @ matrix
    except DocumentValueError:
        return (None,)

    return tuple(
        clip and tuple(to_user.apply(point) for point in clip)
        for clip in found.clips
    )


class _ClipScanner:
    """Alanları içeriğin başındaki uzayda tutar."""

    def __init__(self, wanted: int) -> None:
        self.found: _State | None = None
        self._wanted = wanted
        self._state = _State()
        self._saved: list[_State] = []
        self._path: list[Instruction] = []
        self._is_clipping = False

    def handle(self, item: Instruction) -> None:
        state, operator = self._state, item.operator

        if item.index == self._wanted:
            self.found = _State(state.matrix, state.clips)
        elif operator == SAVE:
            self._saved.append(
                _State(state.matrix, state.clips, state.clips_text)
            )
        elif operator == RESTORE and self._saved:
            self._state = self._saved.pop()
        elif operator == CONCAT:
            state.matrix = _concatenated(item, state.matrix)
        elif operator in PATH_OPERATORS:
            self._path.append(item)
        elif operator in CLIPS:
            self._is_clipping = True
        elif operator in _PATH_ENDS:
            if self._is_clipping:
                state.clips += (self._area(),)

            self._path, self._is_clipping = [], False
        elif operator == _TEXT_MODE:
            state.clips_text = (
                item.operands is None
                or not item.operands
                or item.operands[0] >= _FIRST_CLIPPING_MODE
            )
        elif operator == _END_TEXT and state.clips_text:
            state.clips += (None,)

    def _area(self) -> _Polygon:
        matrix = self._state.matrix

        if matrix is None:
            return None

        try:
            points = polygon(self._path)
        except (DocumentValueError, TypeError, ValueError):
            return None

        return points and tuple(matrix.apply(point) for point in points)


def _concatenated(item: Instruction, matrix: Matrix | None) -> Matrix | None:
    try:
        return matrix and Matrix(*item.operands) @ matrix
    except (DocumentValueError, TypeError):
        return None


def _covers(clip: _Polygon, visible: Quad) -> bool:
    """Dışbükey alanın her kenarı, bütün köşeleri kendi tarafında tutar."""
    if clip is None:
        return False

    points = np.array([(point.x, point.y) for point in clip])
    sides = np.roll(points, -1, axis=0) - points
    corners = np.array([(point.x, point.y) for point in visible.corners])
    offsets = corners[:, None] - points
    crosses = sides[:, 0] * offsets[..., 1] - sides[:, 1] * offsets[..., 0]
    limit = _TOLERANCE * np.linalg.norm(sides, axis=1)

    return bool((crosses >= -limit).all() or (crosses <= limit).all())
