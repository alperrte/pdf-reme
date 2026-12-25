"""Renklerin gri karşılığının, PDF motoruna çizdirilerek okunması. ICC,
CMYK, Separation ve Lab renkleri böylece ekranda göründükleri tonu alır."""

from collections.abc import Generator, Iterable
from contextlib import closing
from io import BytesIO

import cv2
import numpy as np
import pikepdf
from pikepdf import Array, Dictionary, Name, Page, Stream

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.infrastructure.pdf.color.color_spaces import (
    GRAY_SPACES,
    RGB_SPACES,
    UnsafeColorError,
    cache_key,
    is_ink_based,
)
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import (
    render_layers,
)
from pdf_reme.infrastructure.pdf.enhancement.page_content import (
    copy_stream,
)

Color = tuple[float, ...]

_WHITE = 255
_LUMA = (0.299, 0.587, 0.114)
# %100 siyah mürekkebin ekrandaki tonu: gri belgede tam siyah olur.
INK_BLACK = 33
_CELL = 2
_COLUMNS = 256
_STRIP_SAMPLES = 256
# Bir seferde çizilen piksel; büyük görsel şeritlere bölünür.
_MAX_BAND_PIXELS = 40_000_000
# Görselin kendi renklerini gizleyen veya çizimi etkilemeyen anahtarlar.
_DROPPED_IMAGE_KEYS = (
    "/SMask",
    "/Alternates",
    "/OC",
    "/Metadata",
    "/StructParent",
    "/OPI",
)


def scale_ink_black(gray: np.ndarray) -> np.ndarray:
    """Mürekkep siyahını tam siyaha taşır; beyaz yerinde kalır."""
    return np.maximum(0, (gray - INK_BLACK) * _WHITE / (_WHITE - INK_BLACK))


class GrayProbe:
    """Tek bir belge için kullanılır; okunan renkleri hatırlar."""

    def __init__(self, token: CancellationToken) -> None:
        self._token = token
        self._known: dict[object, dict[Color, float]] = {}

    def grays(
        self,
        pdf: pikepdf.Pdf,
        space,
        colors: Iterable[Color],
    ) -> dict[Color, float]:
        """Her rengin 0 (siyah) ile 1 (beyaz) arasındaki tonu."""
        if space in GRAY_SPACES:
            return {color: color[0] for color in colors}

        if space in RGB_SPACES:
            return {
                color: sum(
                    weight * min(1.0, max(0.0, value))
                    for weight, value in zip(_LUMA, color)
                )
                for color in colors
            }

        known = self._known.setdefault(cache_key(space), {})
        missing = [color for color in set(colors) if color not in known]

        if missing:
            values = self._draw_colors(pdf, space, missing)

            if is_ink_based(space):
                values = scale_ink_black(values)

            known.update(zip(missing, (values / _WHITE).tolist()))

        return known

    def strip(
        self,
        pdf: pikepdf.Pdf,
        space,
        function,
        domain: tuple[float, float],
    ) -> np.ndarray:
        """Renk geçişinin `domain` boyunca eşit aralıklı tonları (0-1)."""
        shading = Dictionary(
            ShadingType=2,
            ColorSpace=space,
            Coords=Array([0, 0, _STRIP_SAMPLES, 0]),
            Domain=Array(list(domain)),
            Function=function,
        )
        layer = self._draw(
            pdf,
            Dictionary(Shading=Dictionary(S=shading)),
            b"/S sh",
            (_STRIP_SAMPLES, _CELL),
        )
        values = _opaque_gray(layer)[0]

        if is_ink_based(space):
            values = scale_ink_black(values)

        return values / _WHITE

    def image(
        self,
        pdf: pikepdf.Pdf,
        image: Stream,
        space,
    ) -> tuple[np.ndarray, np.ndarray | None]:
        """Görselin kendi pikselleriyle gri hâli ve, renk anahtarı varsa,
        görünen pikselleri."""
        width, height = int(image.Width), int(image.Height)
        bare = copy_stream(pdf, image)

        for key in _DROPPED_IMAGE_KEYS:
            if key in bare:
                del bare[key]

        has_key = isinstance(bare.get("/Mask"), Array)

        if "/Mask" in bare and not has_key:
            del bare["/Mask"]

        rows = max(1, min(height, _MAX_BAND_PIXELS // width))
        tops = range(0, height, rows)
        gray = np.empty((height, width), np.uint8)
        visible = np.ones((height, width), bool) if has_key else None

        with closing(
            self._draw_bands(pdf, bare, (width, height), rows)
        ) as layers:
            for top, layer in zip(tops, layers):
                self._token.raise_if_cancelled()
                bottom = top + len(layer)

                if visible is not None:
                    visible[top:bottom] = layer[..., 3] > 0
                elif layer[..., 3].min() < _WHITE:
                    raise UnsafeColorError("Görsel çizilemedi.")

                gray[top:bottom] = cv2.cvtColor(layer, cv2.COLOR_RGBA2GRAY)

        if space is not None and is_ink_based(space):
            table = scale_ink_black(np.arange(256, dtype=np.float64))
            gray = cv2.LUT(gray, np.rint(table).astype(np.uint8))

        return gray, visible

    def _draw_colors(
        self,
        pdf: pikepdf.Pdf,
        space,
        colors: list[Color],
    ) -> np.ndarray:
        rows = -(-len(colors) // _COLUMNS)
        content = [b"/C cs"]

        for index, color in enumerate(colors):
            row, column = divmod(index, _COLUMNS)
            values = " ".join(f"{value:.6f}" for value in color)
            content.append(
                f"{values} scn {column * _CELL} {row * _CELL} "
                f"{_CELL} {_CELL} re f".encode()
            )

        layer = self._draw(
            pdf,
            Dictionary(ColorSpace=Dictionary(C=space)),
            b"\n".join(content),
            (_COLUMNS * _CELL, rows * _CELL),
        )
        # Sayfanın ilk satırı en alttadır.
        cells = layer[::-_CELL, ::_CELL].reshape(-1, 4)[: len(colors)]

        return _opaque_gray(cells)

    def _draw(
        self,
        pdf: pikepdf.Pdf,
        resources: Dictionary,
        content: bytes,
        size: tuple[int, int],
    ) -> np.ndarray:
        self._token.raise_if_cancelled()

        with closing(
            _draw_pages(pdf, resources, [content], [size])
        ) as layers:
            return next(layers)

    def _draw_bands(
        self,
        pdf: pikepdf.Pdf,
        image: Stream,
        size: tuple[int, int],
        rows: int,
    ) -> Generator[np.ndarray, None, None]:
        width, height = size
        contents = []
        sizes = []

        for top in range(0, height, rows):
            band = min(rows, height - top)
            offset = band + top - height
            contents.append(
                f"{width} 0 0 {height} 0 {offset} cm /I Do".encode()
            )
            sizes.append((width, band))

        return _draw_pages(
            pdf, Dictionary(XObject=Dictionary(I=image)), contents, sizes
        )


def _draw_pages(
    pdf: pikepdf.Pdf,
    resources: Dictionary,
    contents: list[bytes],
    sizes: list[tuple[int, int]],
) -> Generator[np.ndarray, None, None]:
    """Verilen içerikleri birer sayfaya, bir punto bir piksel olacak
    biçimde çizer: saydam zeminde RGBA."""
    with pikepdf.new() as probe:
        shared = probe.copy_foreign(pdf.make_indirect(resources))

        for content, size in zip(contents, sizes):
            probe.pages.append(
                Page(
                    Dictionary(
                        Type=Name.Page,
                        MediaBox=Array([0, 0, *size]),
                        Resources=shared,
                        Contents=probe.make_stream(content),
                    )
                )
            )

        buffer = BytesIO()
        probe.save(buffer)

    yield from render_layers(buffer.getvalue(), sizes)


def _opaque_gray(layer: np.ndarray) -> np.ndarray:
    if layer[..., 3].min() < _WHITE:
        raise UnsafeColorError("Renk çizilemedi.")

    return layer[..., :3] @ np.array(_LUMA)
