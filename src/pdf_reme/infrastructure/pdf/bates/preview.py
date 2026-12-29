"""Bates önizlemesi: numara, çıktıyı yazan kodla çizilip sayfanın
üzerine konur."""

import logging
import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import numpy as np
import pikepdf
from pikepdf import Array, Dictionary, Name

from pdf_reme.application.bates.preview import (
    BatesPreviewRequest,
    BatesPreviewResult,
)
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.enhancement.result import PreviewImage
from pdf_reme.infrastructure.pdf.bates.page_ink import PageInk, read_ink
from pdf_reme.infrastructure.pdf.bates.stamp import (
    PageStamper,
    StampedPage,
)
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import (
    PageSkipped,
    render_first_layer,
    render_first_page,
    single_page,
)
from pdf_reme.infrastructure.pdf.enhancement.page_geometry import (
    PageFrame,
    Rect,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.pdf_source import (
    check_source_file,
    open_compressible_source,
)

logger = logging.getLogger(__name__)

# A4 sayfada yaklaşık 200 DPI: yakınlaştırınca numara net kalır.
_MAX_PIXELS = 4_000_000


@dataclass(frozen=True)
class _DrawnPage:
    number: int
    pixels: np.ndarray
    ink: PageInk | None


class PdfBatesPreview:
    """Açık belge. Son sayfanın çizimi saklanır: ayar değiştiğinde
    yalnızca numara yeniden çizilir."""

    def __init__(self, source_path: str | Path) -> None:
        source = Path(source_path)
        check_source_file(source)
        self._pdf = open_compressible_source(source)
        self._drawn: _DrawnPage | None = None

    @property
    def page_count(self) -> int:
        return len(self._pdf.pages)

    def close(self) -> None:
        self._drawn = None
        self._pdf.close()

    def render(
        self,
        page_number: int,
        request: BatesPreviewRequest,
        cancellation: CancellationToken | None = None,
    ) -> BatesPreviewResult:
        """Boyutu okunamayan sayfada PDF_OBJECT_ERRORS yükseltir."""
        token = cancellation or CancellationToken()
        token.raise_if_cancelled()
        page = self._pdf.pages[page_number - 1]
        drawn = self._draw_page(page_number, page)
        token.raise_if_cancelled()

        if request.number is None:
            return BatesPreviewResult(_image(drawn.pixels))

        pixels, stamped = _with_number(drawn, self._pdf, page, request)

        return BatesPreviewResult(
            _image(pixels), stamped.position, stamped.overlaps
        )

    def _draw_page(
        self,
        page_number: int,
        page: pikepdf.Page,
    ) -> _DrawnPage:
        if self._drawn is None or self._drawn.number != page_number:
            # Yeni sayfa çizilirken öncekinin pikselleri durmasın.
            self._drawn = None
            pixels = _page_pixels(self._pdf, page)

            with single_page(self._pdf, page) as single:
                ink = read_ink(
                    page,
                    partial(render_first_page, single, annotations=True),
                )

            self._drawn = _DrawnPage(page_number, pixels, ink)

        return self._drawn


def _image(pixels: np.ndarray) -> PreviewImage:
    height, width = pixels.shape[:2]

    return PreviewImage(width, height, pixels.tobytes())


def _page_pixels(pdf: pikepdf.Pdf, page: pikepdf.Page) -> np.ndarray:
    frame = PageFrame.of(page)
    scale = math.sqrt(_MAX_PIXELS / (frame.width * frame.height))
    size = (
        max(1, round(frame.width * scale)),
        max(1, round(frame.height * scale)),
    )

    try:
        with _drawable_copy(pdf, page) as single:
            return render_first_page(single, size, annotations=True)
    except (PageSkipped, *PDF_OBJECT_ERRORS) as error:
        # Numaranın yeri boş sayfada da görülür.
        logger.warning("Sayfa çizilemedi: %s", type(error).__name__)

        return np.full((size[1], size[0], 3), 255, np.uint8)


@contextmanager
def _drawable_copy(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
) -> Iterator[pikepdf.Pdf]:
    with single_page(pdf, page) as single:
        for annotation in single.pages[0].obj.get("/Annots", []):
            # QtPdf form alanlarını çizmez; sıradan annotation olarak
            # kayıtlı görünümleri çizilir.
            if annotation.get("/Subtype") == Name.Widget:
                annotation["/Subtype"] = Name.Stamp

        yield single


def _with_number(
    drawn: _DrawnPage,
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    request: BatesPreviewRequest,
) -> tuple[np.ndarray, StampedPage]:
    pixels = drawn.pixels
    height, width = pixels.shape[:2]
    text = request.format.text(request.number)

    with pikepdf.new() as blank:
        # Kutular ve dönüş üst düğümden miras alınmış olabilir. Kutular
        # kaynağa ait olduğundan değerleriyle yeniden kurulur.
        copied = Dictionary(
            Type=Name.Page,
            MediaBox=Array(list(page.mediabox)),
            CropBox=Array(list(page.cropbox)),
            Rotate=page.rotation,
            UserUnit=PageFrame.of(page).user_unit,
        )
        blank.pages.append(pikepdf.Page(blank.make_indirect(copied)))
        stamped = PageStamper(blank, request.style, request.format).stamp(
            blank.pages[0], text, drawn.ink
        )
        # Notlar ve form alanları numaranın üstünde durur.
        numbered = (
            _drawn_with_number(pdf, page, request, drawn.ink, (width, height))
            if _is_covered(page, stamped)
            else None
        )

        if numbered is None:
            layer = render_first_layer(blank, (width, height))
            numbered = _combined(pixels, layer, PageFrame.of(page), stamped)

    return numbered, stamped


def _drawn_with_number(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    request: BatesPreviewRequest,
    ink: PageInk | None,
    size: tuple[int, int],
) -> np.ndarray | None:
    """Çıktıdaki sayfanın kendisi; çizilemiyorsa None."""
    try:
        with _drawable_copy(pdf, page) as single:
            PageStamper(single, request.style, request.format).stamp(
                single.pages[0], request.format.text(request.number), ink
            )

            return render_first_page(single, size, annotations=True)
    except (PageSkipped, *PDF_OBJECT_ERRORS) as error:
        logger.warning(
            "Numaralı sayfa çizilemedi: %s", type(error).__name__
        )

        return None


def _is_covered(page: pikepdf.Page, stamped: StampedPage) -> bool:
    frame = PageFrame.of(page)
    number = Rect(stamped.left, stamped.bottom, stamped.right, stamped.top)

    try:
        return any(
            Rect(*(float(value) for value in annotation.Rect))
            .transform(frame.to_display)
            .intersect(number)
            .area
            for annotation in page.obj.get("/Annots", [])
            if "/AP" in annotation and "/Rect" in annotation
        )
    except PDF_OBJECT_ERRORS as error:
        # Bozuk not listesi önizlemeyi engellemesin.
        logger.warning("Notlar okunamadı: %s", type(error).__name__)

        return False


def _combined(
    pixels: np.ndarray,
    layer: np.ndarray,
    frame: PageFrame,
    stamped: StampedPage,
) -> np.ndarray:
    """Yalnızca numaranın çevresi birleştirilir."""
    height, width = pixels.shape[:2]
    columns = slice(
        max(0, math.floor(stamped.left / frame.width * width) - 1),
        math.ceil(stamped.right / frame.width * width) + 1,
    )
    rows = slice(
        max(0, math.floor((1 - stamped.top / frame.height) * height) - 1),
        math.ceil((1 - stamped.bottom / frame.height) * height) + 1,
    )
    drawn = layer[rows, columns].astype(np.uint16)
    remaining = 255 - drawn[..., 3:]
    combined = pixels.copy()
    combined[rows, columns] = np.minimum(
        drawn[..., :3] + (combined[rows, columns] * remaining + 127) // 255,
        255,
    )

    return combined
