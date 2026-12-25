"""Tek sayfalık önizleme: sayfa, gerçek çıktıyla aynı yoldan işlenir."""

from io import BytesIO
from pathlib import Path

import numpy as np
import pikepdf

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.enhancement.options import (
    ScanEnhancementOptions,
)
from pdf_reme.application.enhancement.result import (
    PagePreview,
    PageResult,
    PageTreatment,
    PreviewImage,
)
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import (
    PageSkipped,
    copy_layers,
    render_pdf,
)
from pdf_reme.infrastructure.pdf.enhancement.page_enhancer import (
    PreparedPage,
    enhance_page,
    prepare_page,
    shrink_prepared,
)
from pdf_reme.infrastructure.pdf.enhancement.page_geometry import PageFrame
from pdf_reme.infrastructure.pdf.enhancement.pipeline import (
    PAGE_ERRORS,
    skip_reason,
)
from pdf_reme.infrastructure.pdf.pdf_source import (
    check_source_file,
    open_compressible_source,
)

# A4 sayfada yaklaşık 200 DPI: yakınlaştırınca harfler okunur kalır.
_MAX_PIXELS = 4_000_000


class PdfEnhancementPreview:
    """Açık belge. Son sayfanın ölçümü saklanır: ayar değiştiğinde
    yalnızca filtreler yeniden çalışır."""

    def __init__(self, source_path: str | Path) -> None:
        source = Path(source_path)
        check_source_file(source)
        self._pdf = open_compressible_source(source)
        self._prepared: tuple[tuple[int, bool], PreparedPage] | None = None
        self._before: tuple[int, PreviewImage] | None = None

    @property
    def page_count(self) -> int:
        return len(self._pdf.pages)

    def close(self) -> None:
        self._prepared = None
        self._before = None
        self._pdf.close()

    def render(
        self,
        page_number: int,
        options: ScanEnhancementOptions,
        cancellation: CancellationToken | None = None,
    ) -> PagePreview:
        token = cancellation or CancellationToken()
        token.raise_if_cancelled()
        page = self._pdf.pages[page_number - 1]
        before = self._draw_original(page_number, page)
        token.raise_if_cancelled()

        try:
            prepared = self._prepare(
                page_number, page, options.allow_page_raster
            )
            token.raise_if_cancelled()

            with pikepdf.new() as single:
                single.pages.append(page)
                copy_layers(self._pdf, single)
                copy = single.pages[0]
                done = enhance_page(
                    single, copy, page_number, prepared, options
                )
                token.raise_if_cancelled()
                after = _draw(single, copy)
        except (PageSkipped, *PAGE_ERRORS) as error:
            return PagePreview(
                before,
                before,
                PageResult(
                    page_number, PageTreatment.SKIPPED, skip_reason(error)
                ),
            )

        return PagePreview(before, after, done.result)

    def _draw_original(
        self,
        page_number: int,
        page: pikepdf.Page,
    ) -> PreviewImage:
        if self._before is None or self._before[0] != page_number:
            with pikepdf.new() as single:
                single.pages.append(page)
                copy_layers(self._pdf, single)
                image = _draw(single, single.pages[0])

            self._before = page_number, image

        return self._before[1]

    def _prepare(
        self,
        page_number: int,
        page: pikepdf.Page,
        allow_raster: bool,
    ) -> PreparedPage:
        key = page_number, allow_raster

        if self._prepared is None or self._prepared[0] != key:
            # Yeni sayfa çizilirken öncekinin pikselleri bellekte durmasın.
            self._prepared = None
            prepared = prepare_page(self._pdf, page, allow_raster)
            self._prepared = key, shrink_prepared(prepared, _MAX_PIXELS)

        return self._prepared[1]


def _draw(single: pikepdf.Pdf, page: pikepdf.Page) -> PreviewImage:
    frame = PageFrame.of(page)
    scale = (_MAX_PIXELS / (frame.width * frame.height)) ** 0.5
    size = (
        max(1, round(frame.width * scale)),
        max(1, round(frame.height * scale)),
    )
    buffer = BytesIO()
    single.save(buffer, compress_streams=False)
    pixels = render_pdf(buffer.getvalue(), size, annotations=True)

    return PreviewImage(*size, np.ascontiguousarray(pixels).tobytes())
