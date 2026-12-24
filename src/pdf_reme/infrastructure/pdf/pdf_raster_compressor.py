"""Sayfaları görüntüye çeviren, metni ve formu kaybettiren sıkıştırma.
Yalnızca kullanıcının açık izniyle çağrılır."""

from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path

import pikepdf
from pikepdf import Array, Dictionary, Name, Stream, String
from PIL import Image, ImageChops
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.errors import (
    SourceRejectedError,
)
from pdf_reme.application.compression.progress import (
    CompressionStage,
    StepCallback,
)
from pdf_reme.infrastructure.pdf.pdf_output_validator import (
    PdfOutputValidator,
)
from pdf_reme.infrastructure.pdf.pdf_page_renderer import (
    open_drawable_source,
    raster_page_content,
    raster_unavailable,
    render_page,
    render_size,
    user_unit,
    visible_page_size,
)

# Boyut kestiriminde baştan, ortadan ve sondan birer sayfa örneklenir.
SAMPLE_PAGE_COUNT = 3
# Adımın sayfa çizme payı; kalanı yazma ve doğrulamadır.
_PAGES_SHARE = 0.8

_RENDER_ERRORS = (
    pikepdf.PdfError,
    ArithmeticError,
    AttributeError,
    TypeError,
    ValueError,
    Image.DecompressionBombError,
)


@contextmanager
def _render_failures() -> Iterator[None]:
    try:
        yield
    except SourceRejectedError:
        raise
    except _RENDER_ERRORS as error:
        raise raster_unavailable("PDF görüntüye çevrilemedi.") from error


class PdfRasterCompressor:
    def __init__(
        self,
        validator: PdfOutputValidator | None = None,
    ) -> None:
        self._validator = validator or PdfOutputValidator()

    def estimate_size(
        self,
        source_path: str | Path,
        dpi: int,
        quality: int,
        cancellation: CancellationToken | None = None,
    ) -> int:
        """Örnek sayfaların ortalamasından aday boyutu kestirir."""
        token = cancellation or CancellationToken()

        with (
            _render_failures(),
            open_drawable_source(Path(source_path)) as (pdf, document),
        ):
            count = len(pdf.pages)
            step = (count - 1) / (SAMPLE_PAGE_COUNT - 1)
            indexes = {
                round(position * step)
                for position in range(SAMPLE_PAGE_COUNT)
            }
            total = 0

            for index in sorted(indexes):
                token.raise_if_cancelled()
                data, _, _ = self._encode_page(
                    document,
                    index,
                    visible_page_size(pdf.pages[index]),
                    dpi,
                    quality,
                )
                total += len(data)

            return total * count // len(indexes)

    def apply(
        self,
        source_path: str | Path,
        candidate_path: str | Path,
        dpi: int,
        quality: int,
        cancellation: CancellationToken | None = None,
        size_limit: int | None = None,
        progress: StepCallback | None = None,
    ) -> int | None:
        """Doğrulanmış adayı henüz var olmayan candidate_path'e yazıp
        boyutunu döner; hata olursa adayı siler. Görseller `size_limit`
        baytına ulaşırsa yazmadan None döner."""
        source = Path(source_path)
        candidate = Path(candidate_path)
        token = cancellation or CancellationToken()

        if candidate.exists():
            raise FileExistsError(f"Çıktı dosyası zaten var: {candidate}")

        try:
            with _render_failures():
                if not self._write(
                    source,
                    candidate,
                    dpi,
                    quality,
                    token,
                    size_limit,
                    progress,
                ):
                    return None

            if progress is not None:
                progress(CompressionStage.VALIDATING, _PAGES_SHARE)

            self._validator.validate_raster(source, candidate, token)
        except BaseException:
            candidate.unlink(missing_ok=True)
            raise

        return candidate.stat().st_size

    def _write(
        self,
        source: Path,
        candidate: Path,
        dpi: int,
        quality: int,
        token: CancellationToken,
        size_limit: int | None,
        progress: StepCallback | None,
    ) -> bool:
        with (
            open_drawable_source(source) as (pdf, document),
            pikepdf.new() as output,
        ):
            total = 0

            for index, page in enumerate(pdf.pages):
                token.raise_if_cancelled()

                if progress is not None:
                    progress(
                        CompressionStage.RASTERIZING,
                        _PAGES_SHARE * index / len(pdf.pages),
                    )

                points = visible_page_size(page)
                data, size, mode = self._encode_page(
                    document,
                    index,
                    points,
                    dpi,
                    quality,
                )
                total += len(data)

                if size_limit is not None and total >= size_limit:
                    return False

                self._append_page(
                    output,
                    data,
                    size,
                    mode,
                    points,
                    user_unit(page),
                )

            self._copy_metadata(pdf, output)
            token.raise_if_cancelled()
            output.save(
                candidate,
                object_stream_mode=pikepdf.ObjectStreamMode.generate,
                fix_metadata_version=False,
            )

        return True

    def _encode_page(
        self,
        document: QPdfDocument,
        index: int,
        points: tuple[float, float],
        dpi: int,
        quality: int,
    ) -> tuple[bytes, tuple[int, int], str]:
        image = render_page(document, index, render_size(*points, dpi))
        red, green, blue = image.split()

        if (
            ImageChops.difference(red, green).getbbox() is None
            and ImageChops.difference(green, blue).getbbox() is None
        ):
            image = red

        buffer = BytesIO()
        image.save(
            buffer,
            format="JPEG",
            quality=quality,
            optimize=True,
            progressive=True,
        )

        return buffer.getvalue(), image.size, image.mode

    def _append_page(
        self,
        output: pikepdf.Pdf,
        data: bytes,
        size: tuple[int, int],
        mode: str,
        points: tuple[float, float],
        unit: float,
    ) -> None:
        image = Stream(output, data)
        image.Type = Name.XObject
        image.Subtype = Name.Image
        image.Width, image.Height = size
        image.ColorSpace = (
            Name.DeviceGray if mode == "L" else Name.DeviceRGB
        )
        image.BitsPerComponent = 8
        image.Filter = Name.DCTDecode
        width, height = (value / unit for value in points)
        page = Dictionary(
            Type=Name.Page,
            MediaBox=Array([0, 0, round(width, 4), round(height, 4)]),
            Resources=Dictionary(
                XObject=Dictionary(Im0=output.make_indirect(image))
            ),
            Contents=output.make_stream(raster_page_content(width, height)),
        )

        if unit != 1:
            page.UserUnit = unit

        output.pages.append(pikepdf.Page(page))

    def _copy_metadata(
        self,
        source: pikepdf.Pdf,
        output: pikepdf.Pdf,
    ) -> None:
        """Yalnızca Info metinleri ve XMP taşınır; kaynaktaki başka
        hiçbir nesne (JavaScript, ek dosya, eylem) çıktıya geçmez."""
        info = source.trailer.get("/Info")

        if isinstance(info, Dictionary):
            entries = Dictionary()

            for key in info:
                value = info[key]

                if isinstance(value, String):
                    entries[key] = String(bytes(value))
                elif isinstance(value, Name):
                    entries[key] = Name(str(value))

            output.trailer.Info = output.make_indirect(entries)

        metadata = source.Root.get("/Metadata")

        if isinstance(metadata, Stream):
            output.Root.Metadata = output.make_stream(
                metadata.read_bytes(),
                Type=Name.Metadata,
                Subtype=Name.XML,
            )
