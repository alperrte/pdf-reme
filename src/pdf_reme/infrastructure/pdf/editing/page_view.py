"""Denetlenen tek sayfalık kopyanın içeriği ve QtPdf ile çizilmiş görüntüsü.

Sayfa bir kez olduğu gibi, bir kez de düzenlenen komutlar boyamadan çizilir;
aradaki fark yalnızca o komutların mürekkebidir."""

from collections.abc import Callable, Collection, Iterable, Sequence
from functools import cached_property
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Self

import cv2
import numpy as np
from pikepdf import Array, Dictionary, Object, Pdf

from pdf_reme.domain.document.source import (
    FormPath,
    ResourceReference,
    SourceReference,
)
from pdf_reme.domain.document.text import Glyph, TextRenderingMode
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.page_content_reader import (
    read_page_content,
)
from pdf_reme.infrastructure.pdf.editing.content_patch import Patch
from pdf_reme.infrastructure.pdf.editing.pixel_area import PixelArea
from pdf_reme.infrastructure.pdf.editing.scope_writer import (
    Additions,
    ContentScope,
)
from pdf_reme.infrastructure.pdf.editing.working_document import (
    PageObjects,
    WorkingDocument,
)
from pdf_reme.infrastructure.pdf.fonts.font_reader import Font, read_font
from pdf_reme.infrastructure.pdf.fonts.font_style import FontStyle
from pdf_reme.infrastructure.pdf.pdf_page_renderer import (
    open_document,
    render_page,
)

# Punto başına piksel ve en uzun kenar.
_SCALE = 2.0
_MAX_SIDE = 4000
# Kenar yumuşatmadan büyük renk farkı.
INK = 8
# Bir pikselden az kayan harfin komşu tonları aşabileceği pay, karşıtlığın
# üçte biridir. Yerinde kalan harflerde ölçülen en büyük pay 0,22'dir.
_ROUNDED_PART = 3
_WHITE = 255
_INVISIBLE = TextRenderingMode.INVISIBLE
_NOTHING: Additions = {}

_FontKey = tuple[FormPath, ResourceReference]


class PageView:
    """`with` ile kullanılır."""

    def __init__(
        self,
        path: Path,
        document: WorkingDocument,
        check_cancelled: Callable[[], None],
    ) -> None:
        self._path = path
        self._document = document
        self._check_cancelled = check_cancelled
        self._budget = ContentBudget(ContentLimits(), check_cancelled)
        self._scopes: dict[FormPath, ContentScope] = {}
        self._fonts: dict[_FontKey, tuple[Object, Font] | None] = {}
        self._folder = TemporaryDirectory(
            dir=path.parent, ignore_cleanup_errors=True
        )
        self._file_numbers = count()
        self.content = read_page_content(
            document,
            document.page_reference(0),
            check_cancelled=check_cancelled,
        )
        geometry = self.content.geometry
        width, height = geometry.display_size
        scale = min(_SCALE, _MAX_SIDE / max(width, height))
        self.size = (
            max(1, round(width * scale)),
            max(1, round(height * scale)),
        )
        matrix = geometry.to_image(*self.size)
        self._linear = np.array(((matrix.a, matrix.b), (matrix.c, matrix.d)))
        self._offset = np.array((matrix.e, matrix.f))

    @classmethod
    def open(cls, path: Path, check_cancelled: Callable[[], None]) -> Self:
        document = WorkingDocument.open(
            path, allow_encrypted=False, allow_signed=False
        )

        try:
            return cls(path, document, check_cancelled)
        except BaseException:
            document.close()
            raise

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._document.close()
        self._folder.cleanup()

    @property
    def document(self) -> WorkingDocument:
        return self._document

    @property
    def page(self) -> Object:
        return self._document.pdf.pages[0].obj

    @property
    def root(self) -> Object:
        return self._document.pdf.Root

    @cached_property
    def full(self) -> np.ndarray:
        return self._rendered(self._path)

    def without(self, commands: Collection[SourceReference]) -> np.ndarray:
        """Sayfa, aynı içerikteki `commands` boyamadan. Metin yine yazılır:
        ondan sonraki metnin yeri kalemin gittiği yola bağlıdır."""
        if not commands:
            return self.full

        modes = {
            glyph.source: glyph.style.rendering_mode
            for glyph in self.content.glyphs
            if glyph.source in commands
        }
        images = {image.source for image in self.content.images}
        path = next(iter(commands)).form_path
        scope = self.scope(path)
        patches = [
            Patch(
                command.span,
                b" "
                if command in images
                else b" %d Tr %s %d Tr "
                % (
                    _INVISIBLE,
                    # Metin iki akışa bölünemez; sınır bir boşluktur.
                    b"\n".join(scope.source_bytes(command.span)),
                    modes.get(command, TextRenderingMode.FILL),
                ),
            )
            for command in commands
        ]

        return self.changed(path, patches)

    def changed(
        self,
        path: FormPath,
        patches: Sequence[Patch],
        additions: Additions = _NOTHING,
    ) -> np.ndarray:
        """Sayfanın, yalnızca bu çizim için değiştirilmiş hali."""
        return self._drawn(
            lambda: self.scope(path).write(patches, additions)
        )

    def replaced(self, objects: PageObjects) -> np.ndarray:
        """Aynı boydaki sayfanın `objects` ile çizilmiş hali."""
        return self._drawn(lambda: self._document.put(0, objects))

    def _drawn(self, change: Callable[[], None]) -> np.ndarray:
        original = self._document.objects(self.content.page)
        target = self._new_path()

        try:
            change()
            self._document.pdf.save(target)
        finally:
            self._document.put(0, original)

        return self._rendered(target)

    def pixels(self, points: np.ndarray) -> np.ndarray:
        """Kullanıcı uzayındaki noktaların piksel koordinatları."""
        return points @ self._linear + self._offset

    def quads(self, glyphs: Iterable[Glyph]) -> np.ndarray:
        return self.pixels(user_quads(glyphs))

    def em(self, glyph: Glyph) -> float | None:
        """Yazı boyutunun görüntüdeki piksel karşılığı; bilinmiyorsa None."""
        axes = self.axes(glyph)

        return None if axes is None else float(
            np.linalg.norm(axes[1] @ self._linear)
        )

    def axes(self, glyph: Glyph) -> np.ndarray | None:
        """Kullanıcı uzayında bir em boyundaki sağ ve yukarı vektörleri.
        Genişliği veya yüksekliği olmayan harften bulunamaz."""
        font = self._font(glyph)

        if font is None:
            return None

        _, reader = font
        character = next(iter(reader.characters(glyph.code) or ()), None)
        height = reader.ascent - reader.descent

        if character is None or not character.width or not height:
            return None

        quad = user_quads([glyph])[0]

        return np.array(
            (
                (quad[1] - quad[0]) / character.width,
                (quad[3] - quad[0]) / height,
            )
        )

    def visible_size(self, glyph: Glyph) -> float | None:
        """Bir em'in kullanıcı uzayında yazı yönüne dik yüksekliği."""
        axes = self.axes(glyph)

        if axes is None:
            return None

        width = np.linalg.norm(axes[0])

        return float(abs(np.linalg.det(axes)) / width) if width else None

    def ink(
        self, area: PixelArea, *groups: Sequence[Glyph]
    ) -> list[np.ndarray]:
        """Her grubun boş sayfaya siyahla, tek başına çizilmiş hâli (0-255):
        kırpılmasa ve örtülmese görünecek mürekkep. Piksel ızgarası
        sayfanınkiyle aynıdır. Ölçülemeyen harf çizilmez."""
        path = self._new_path()

        with Pdf.new() as pdf:
            for glyphs in groups:
                self._add_ink_page(pdf, area, glyphs)

            pdf.save(path)

        rows, columns = area.shape

        with open_document(path) as document:
            return [
                _WHITE
                - np.asarray(
                    render_page(document, index, (columns, rows))
                ).min(axis=2)
                for index in range(len(groups))
            ]

    def _add_ink_page(
        self, pdf: Pdf, area: PixelArea, glyphs: Sequence[Glyph]
    ) -> None:
        names: dict[int, str] = {}
        fonts, lines = Dictionary(), []

        for glyph in glyphs:
            axes = self.axes(glyph)

            if axes is None:
                continue

            value, reader = self._font(glyph)
            name = names.get(id(reader))

            if name is None:
                name = names[id(reader)] = f"/F{len(names)}"
                # Sayfanın içine doğrudan yazılmış font kopyalanamaz.
                fonts[name] = pdf.copy_foreign(
                    self._document.pdf.make_indirect(value)
                )

            origin = self.pixels(np.array((glyph.origin.x, glyph.origin.y)))
            matrix = np.vstack(
                (axes @ self._linear, origin - (area.left, area.bottom))
            ) * (1 / _SCALE, -1 / _SCALE)
            lines.append(
                b"%s 1 Tf %s Tm <%s> Tj"
                % (
                    name.encode(),
                    " ".join(f"{item:.8f}" for item in matrix.flat).encode(),
                    glyph.code.hex().encode(),
                )
            )

        rows, columns = area.shape
        page = pdf.add_blank_page(
            page_size=(columns / _SCALE, rows / _SCALE)
        ).obj
        page.MediaBox = Array([0, 0, columns / _SCALE, rows / _SCALE])
        page.Resources = Dictionary(Font=fonts)
        page.Contents = pdf.make_stream(b"BT " + b"\n".join(lines) + b" ET")

    def font_object(self, glyph: Glyph) -> Object | None:
        font = self._font(glyph)

        return None if font is None else font[0]

    def font_style(self, glyph: Glyph) -> FontStyle | None:
        font = self._font(glyph)

        return None if font is None else font[1].style

    def _font(self, glyph: Glyph) -> tuple[Object, Font] | None:
        reference = glyph.style.font

        if not isinstance(reference, ResourceReference):
            return None

        key = glyph.source.form_path, reference

        if key not in self._fonts:
            value = self.scope(key[0]).find(reference)
            font = value and read_font(value, self._budget)
            self._fonts[key] = (
                (value, font) if isinstance(font, Font) else None
            )

        return self._fonts[key]

    def scope(self, path: FormPath) -> ContentScope:
        if path not in self._scopes:
            self._scopes[path] = ContentScope(
                self._document, self.content, path
            )

        return self._scopes[path]

    def _rendered(self, path: Path) -> np.ndarray:
        self._check_cancelled()

        with open_document(path) as document:
            return np.asarray(render_page(document, 0, self.size))

    def _new_path(self) -> Path:
        return Path(self._folder.name) / f"{next(self._file_numbers)}.pdf"


def user_quads(glyphs: Iterable[Glyph]) -> np.ndarray:
    """Harf başına kullanıcı uzayında dört köşe. Yüz binlerce harflik sayfada
    ara listeler belleği katlar; sayılar doğrudan diziye yazılır."""
    return np.fromiter(
        (
            value
            for glyph in glyphs
            for corner in glyph.quad.corners
            for value in (corner.x, corner.y)
        ),
        dtype=float,
    ).reshape(-1, 4, 2)


def moved_ink(first: np.ndarray, second: np.ndarray) -> np.ndarray:
    """İki çizimde harfin yuvarlanmış yerinden kaynaklanmayan farklar. Aynı
    yerdeki harf komşu piksele veya bir pikselin kesri kadar yana
    yuvarlanabilir; boş zeminde beliren veya kaybolan mürekkebe pay yoktur."""
    low, high = (
        change(first, np.ones((3, 3), np.uint8))
        for change in (cv2.erode, cv2.dilate)
    )
    # Çıkarma sıfırın altına inmez; büyük sayfada geniş ara tür gerekmez.
    excess = np.maximum(
        cv2.subtract(low, second), cv2.subtract(second, high)
    )
    margin = INK + cv2.subtract(high, low) // _ROUNDED_PART

    return (excess > margin).any(axis=2)


def differs(first: np.ndarray, second: np.ndarray) -> np.ndarray:
    return np.abs(first.astype(np.int16) - second).max(axis=2) > INK
