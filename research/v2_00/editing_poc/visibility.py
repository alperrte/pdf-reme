"""Seçilen işlemlerin sayfada gerçekten ne çizdiğinin QtPdf ile ölçülmesi.

Sayfa bir kez olduğu gibi, bir kez de o işlemler çizmeden görüntülenir;
aradaki fark yalnızca o işlemlerin mürekkebidir. Aynı harfler boş sayfaya tek
başına da çizilir: bu, kırpılmasa ve örtülmese görünecek mürekkeptir."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pikepdf
from pikepdf import Array, Dictionary

from pdf_reme.infrastructure.pdf.enhancement.page_geometry import (
    PageFrame,
    operands,
)

from .content import Patch
from .editing import numbers, write_scope
from .engines import display_quads, render_pixels, render_qt
from .matrices import Matrix, multiply
from .reader import SHOW_OPERATORS, Glyph, PageContent, Scope, read_page

_SCALE = 2.0
_MAX_SIDE = 4000
# Kenar yumuşatmadan büyük renk farkı.
INK = 8
_WHITE = 255
# Birim karenin tamamını boyar: görselin yerine konunca görselin görünen
# alanını verir. Zemin iki renkten en az birinden farklıdır.
_MARKERS = tuple(b"q %d g 0 0 1 1 re f Q" % gray for gray in (0, 1))


@dataclass(frozen=True)
class Area:
    """Sayfanın dışına da taşabilen piksel dikdörtgeni."""

    left: int
    top: int
    right: int
    bottom: int

    @classmethod
    def around(cls, quads: np.ndarray, margin: int) -> "Area":
        low = np.floor(quads.min(axis=(0, 1))).astype(int) - margin
        high = np.ceil(quads.max(axis=(0, 1))).astype(int) + margin

        return cls(int(low[0]), int(low[1]), int(high[0]), int(high[1]))

    @property
    def shape(self) -> tuple[int, int]:
        return self.bottom - self.top, self.right - self.left

    def touches(self, quads: np.ndarray) -> np.ndarray:
        low, high = quads.min(axis=1), quads.max(axis=1)

        return (
            (low < (self.right, self.bottom)) & (high > (self.left, self.top))
        ).all(axis=1)

    def shifted(self, right: int, down: int) -> "Area":
        return Area(
            self.left + right,
            self.top + down,
            self.right + right,
            self.bottom + down,
        )

    def slices(self, part: "Area") -> tuple[slice, slice]:
        """`part` alanının bu alandan kesilmiş görüntüdeki yeri."""
        return (
            slice(part.top - self.top, part.bottom - self.top),
            slice(part.left - self.left, part.right - self.left),
        )

    def crop(self, image: np.ndarray) -> np.ndarray:
        """Sayfanın dışında kalan pikseller sıfırdır."""
        height, width = image.shape[:2]
        result = np.zeros((*self.shape, *image.shape[2:]), image.dtype)
        top, bottom = max(0, self.top), min(height, self.bottom)
        left, right = max(0, self.left), min(width, self.right)

        if top < bottom and left < right:
            result[
                top - self.top : bottom - self.top,
                left - self.left : right - self.left,
            ] = image[top:bottom, left:right]

        return result

    def inside(self, quad: np.ndarray, border: float = 0.0) -> np.ndarray:
        """Merkezi `quad` içinde kalan pikseller. `border`: kenardan
        içeride bırakılacak pay (piksel); eksiyse alan genişler."""
        sides = np.column_stack((quad[1] - quad[0], quad[3] - quad[0]))
        area = abs(np.linalg.det(sides))

        if not area:
            return np.zeros(self.shape, bool)

        rows, columns = np.indices(self.shape)
        points = np.stack(
            (columns + self.left + 0.5, rows + self.top + 0.5)
        ).reshape(2, -1)
        across = np.linalg.solve(sides, points - quad[0][:, None])
        # Paralelkenarın karşılıklı kenarları arasındaki uzaklık.
        margins = border * np.linalg.norm(sides, axis=0)[::-1] / area
        found = (across >= margins[:, None]) & (
            across <= 1 - margins[:, None]
        )

        return found.all(axis=0).reshape(self.shape)


@dataclass(frozen=True)
class DrawnLayer:
    """`full`: sayfa. `rest`: seçilen işlemler çizmeden sayfa."""

    full: np.ndarray
    rest: np.ndarray
    frame: PageFrame

    @property
    def scale(self) -> np.ndarray:
        """Punto başına piksel; genişlik ve yükseklik ayrı yuvarlanır."""
        height, width = self.rest.shape[:2]

        return np.array((width / self.frame.width, height / self.frame.height))

    @cached_property
    def ink(self) -> np.ndarray:
        return _differs(self.full, self.rest)

    def pixels(self, quads: np.ndarray) -> np.ndarray:
        """Ekran uzayındaki dörtgenlerin piksel koordinatları."""
        return quads * self.scale * (1, -1) + (0, len(self.rest))

    def has_ink(self, quad: np.ndarray) -> bool:
        """`quad`: ekran uzayında sol alt, sağ alt, sağ üst, sol üst."""
        pixels = self.pixels(quad)
        area = Area.around(pixels[None], 0)

        # Dönük harfin çevre kutusuna giren komşu harf sayılmaz.
        return bool((area.crop(self.ink) & area.inside(pixels)).any())


def drawn_layer(
    path: Path, page: int, scope: Scope, indexes: Collection[int]
) -> DrawnLayer:
    """`indexes`: `scope` içeriğindeki metin veya görsel işlemleri."""
    frame, rest = _render_without(path, page, scope, indexes, b"")
    scale = _scale(frame)
    full = render_qt(path, page, scale)

    if full.shape != rest.shape:
        raise ValueError("Görüntü boyutları farklı.")

    return DrawnLayer(full, rest, frame)


def are_all_visible(
    path: Path, content: PageContent, matches: Sequence[Sequence[Glyph]]
) -> bool:
    """Her geçişin her harfi ekranda, kendi yerinde mi görünüyor?"""
    by_scope: dict[Scope, list[Glyph]] = {}

    for match in matches:
        for glyph in match:
            by_scope.setdefault(glyph.show.scope, []).append(glyph)

    starts = np.array([match[0].quad for match in matches])
    middles = starts.mean(axis=1)
    distances = np.linalg.norm(middles[:, None] - middles[None], axis=2)
    np.fill_diagonal(distances, np.inf)
    heights = np.linalg.norm(starts[:, 3] - starts[:, 0], axis=1)

    if (distances.min(axis=1) < heights / 2).any():
        # Üst üste duran iki geçişten biri öbürünün mürekkebini gösterir.
        return False

    with pikepdf.open(path) as pdf:
        page = pdf.pages[content.index]

        return all(
            layer.has_ink(quad)
            for scope, glyphs in by_scope.items()
            for layer in [
                drawn_layer(
                    path,
                    content.index,
                    scope,
                    {glyph.show.instruction.index for glyph in glyphs},
                )
            ]
            for quad in display_quads(
                page, [g for g in glyphs if not g.text.isspace()]
            )
        )


def shown_area(
    path: Path, page: int, scope: Scope, index: int, layer: DrawnLayer
) -> np.ndarray:
    """Görselin sayfada kırpılmadan ve örtülmeden kalan pikselleri. Kendi
    renkleri zeminle aynı olabileceği için yerine düz renk çizilir."""
    return np.logical_or.reduce(
        [
            _differs(
                _render_without(path, page, scope, [index], marker)[1],
                layer.rest,
            )
            for marker in _MARKERS
        ]
    )


def glyph_ink(
    source: pikepdf.Pdf,
    layer: DrawnLayer,
    area: Area,
    groups: Sequence[Sequence[Glyph]],
) -> list[np.ndarray]:
    """Her grubun boş sayfaya siyahla, tek başına çizilmiş hâli (0-255).

    Piksel ızgarası sayfanınkiyle aynıdır; `area` sayfanın dışına taşabilir."""
    height = len(layer.rest)
    x_scale, y_scale = layer.scale.tolist()
    box = Array(
        [
            area.left / x_scale,
            (height - area.bottom) / y_scale,
            area.right / x_scale,
            (height - area.top) / y_scale,
        ]
    )
    to_display = tuple(operands(layer.frame.to_display))

    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        path = Path(folder) / "glyphs.pdf"

        with pikepdf.new() as pdf:
            for glyphs in groups:
                _add_glyph_page(pdf, source, glyphs, box, to_display)

            pdf.save(path)

        rows, columns = area.shape

        return [
            _WHITE - render_pixels(path, index, (columns, rows)).min(axis=2)
            for index in range(len(groups))
        ]


def _add_glyph_page(
    pdf: pikepdf.Pdf,
    source: pikepdf.Pdf,
    glyphs: Sequence[Glyph],
    box: Array,
    to_display: Matrix,
) -> None:
    names: dict[int, str] = {}
    fonts, lines = Dictionary(), []

    for glyph in glyphs:
        state = glyph.show.state
        name = names.get(id(state.font))

        if name is None:
            name = names[id(state.font)] = f"/F{len(names)}"
            # Sayfanın içine doğrudan yazılmış font kopyalanamaz.
            fonts[name] = pdf.copy_foreign(
                source.make_indirect(state.font.resource)
            )

        matrix = multiply((1, 0, 0, 1, glyph.start, 0), glyph.show.matrix)
        lines.append(
            b"%s %s Tf %s Tz %s Ts %s Tm <%s> Tj"
            % (
                name.encode(),
                numbers([state.size]),
                numbers([state.scale * 100]),
                numbers([state.rise]),
                numbers(multiply(matrix, to_display)),
                glyph.code.to_bytes(state.font.code_size, "big").hex().encode(),
            )
        )

    page = pdf.add_blank_page()
    page.obj.MediaBox = box
    page.obj.Resources = Dictionary(Font=fonts)
    page.obj.Contents = pdf.make_stream(b"BT " + b"\n".join(lines) + b" ET")


def same_drawing(before: DrawnLayer, after: DrawnLayer) -> bool:
    """Seçilen işlemler dışında iki sayfa aynı mı görünüyor?"""
    return (
        before.rest.shape == after.rest.shape
        and not _differs(before.rest, after.rest).any()
    )


def _scale(frame: PageFrame) -> float:
    return min(_SCALE, _MAX_SIDE / max(1.0, frame.width, frame.height))


def _render_without(
    path: Path,
    page: int,
    scope: Scope,
    indexes: Collection[int],
    instead: bytes,
) -> tuple[PageFrame, np.ndarray]:
    """Sayfa, seçilen işlemler çizmeden; görsel yerine `instead` çizilir."""
    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        hidden = Path(folder) / "hidden.pdf"

        with pikepdf.open(path) as pdf:
            frame = PageFrame.of(pdf.pages[page])
            content = read_page(pdf, page)
            patches = _hiding_patches(content, scope, indexes, instead)
            write_scope(pdf, content, scope, patches, {})
            pdf.save(hidden)

        return frame, render_qt(hidden, page, _scale(frame))


def _differs(first: np.ndarray, second: np.ndarray) -> np.ndarray:
    return np.abs(first.astype(np.int16) - second).max(axis=2) > INK


def _hiding_patches(
    content: PageContent,
    scope: Scope,
    indexes: Collection[int],
    instead: bytes,
) -> list[Patch]:
    """Metin yazılır ama boyanmaz: ondan sonraki metnin yeri kalemin gittiği
    yola bağlıdır."""
    current = content.scopes[scope]
    modes = {
        glyph.show.instruction.index: glyph.show.state.mode
        for glyph in content.glyphs
        if glyph.show.scope == scope
    }
    patches = []

    for index in indexes:
        item, data = current.instructions[index], instead

        if item.operator in SHOW_OPERATORS:
            shown = current.source.data[item.start : item.end]
            data = b"3 Tr %s %d Tr" % (shown, modes.get(index, 0))

        patches.append(item.replaced_by(data))

    return patches
