import logging
from pathlib import Path

import pikepdf

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.progress import (
    CompressionStage,
    StepCallback,
)
from pdf_reme.application.pdf_analysis import (
    ImageEncoding,
    PdfAnalysisResult,
    PdfImageAnalysis,
    UnsupportedImageReason,
)
from pdf_reme.infrastructure.pdf.pdf_image_optimizer import (
    sample_bits_per_pixel,
)
from pdf_reme.infrastructure.pdf.pdf_image_support import (
    ImageSupport,
    inspect_image,
    inspect_soft_mask,
    read_image_source,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import (
    PDF_OBJECT_ERRORS,
    ObjectId,
    PdfImageUsage,
)
from pdf_reme.infrastructure.pdf.pdf_stream_deduplicator import (
    find_duplicates,
    is_shareable,
)
from pdf_reme.infrastructure.pdf.pdf_stream_optimizer import (
    estimate_saving,
    is_recompressible,
)

logger = logging.getLogger(__name__)

# Analizin sayfa ve görsel adımlarının bittiği oranlar.
_PAGES_SHARE = 0.5
_IMAGES_DONE_SHARE = 0.8
# Ham görseller tahmin için açılır; küçükler sonucu değiştirmez.
_SAMPLED_BYTES_BUDGET = 256 * 1024 * 1024
_MIN_SAMPLED_STREAM_BYTES = 10 * 1024


class _SampleBudget:
    """Bir analizde açılabilecek toplam ham görsel verisi."""

    def __init__(self) -> None:
        self._left = _SAMPLED_BYTES_BUDGET

    def measure(self, raw_image, support: ImageSupport) -> float | None:
        if support.encoding != ImageEncoding.SAMPLES:
            return None

        size = raw_image.Width * raw_image.Height * support.components

        if (
            size > self._left
            or int(raw_image.get("/Length", 0)) < _MIN_SAMPLED_STREAM_BYTES
        ):
            return None

        self._left -= size

        try:
            return sample_bits_per_pixel(read_image_source(raw_image, support))
        except (*PDF_OBJECT_ERRORS, OSError) as error:
            logger.warning("Görsel örneklenemedi: %s", type(error).__name__)
            return None


def _object_key(object_id: str) -> ObjectId:
    number, generation, _ = object_id.split()

    return int(number), int(generation)


class PdfAnalysisService:
    _UNCOMPRESSED_FILTERS = frozenset(
        {
            "/LZWDecode",
            "/ASCII85Decode",
            "/ASCIIHexDecode",
            "/RunLengthDecode",
        }
    )

    # Kayıtta yeniden üretilen nesne ve xref kapsayıcıları.
    _CONTAINER_STREAM_TYPES = frozenset({"/ObjStm", "/XRef"})

    def analyze(
        self,
        input_path: str | Path,
        cancellation: CancellationToken | None = None,
        progress: StepCallback | None = None,
    ) -> PdfAnalysisResult:
        source_path = Path(input_path)
        token = cancellation or CancellationToken()

        self._validate_source(source_path)

        try:
            with pikepdf.open(source_path) as pdf:
                return self._analyze_pdf(
                    source_path,
                    pdf,
                    token,
                    progress,
                )

        except pikepdf.PasswordError as exc:
            raise ValueError(
                "Şifreli PDF analiz edilemez."
            ) from exc

    def _analyze_pdf(
        self,
        source_path: Path,
        pdf,
        token: CancellationToken,
        progress: StepCallback | None,
    ) -> PdfAnalysisResult:
        usage = PdfImageUsage(pdf)
        text_page_count = 0
        vector_page_count = 0

        for index, page in enumerate(pdf.pages):
            token.raise_if_cancelled()

            if progress is not None:
                progress(
                    CompressionStage.ANALYZING,
                    _PAGES_SHARE * index / len(pdf.pages),
                )

            has_text, has_vector = usage.add_page(page)
            text_page_count += has_text
            vector_page_count += has_vector

        file_size = source_path.stat().st_size
        referenced = self._referenced_objects(pdf, token)
        images = self._analyze_images(pdf, usage, referenced, token)

        if progress is not None:
            progress(CompressionStage.ANALYZING, _IMAGES_DONE_SHARE)

        return PdfAnalysisResult(
            source_path=source_path,
            file_size_bytes=file_size,
            **self._measure_streams(
                pdf,
                file_size,
                referenced,
                # Ölçülen görselin kazancı görsel tahminine yazılır.
                {
                    _object_key(image.object_id)
                    for image in images
                    if image.sample_bits_per_pixel is not None
                },
                token,
            ),
            page_count=len(pdf.pages),
            images=images,
            text_page_count=text_page_count,
            vector_page_count=vector_page_count,
        )

    def _analyze_images(
        self,
        pdf,
        usage: PdfImageUsage,
        referenced: set[ObjectId] | None,
        token: CancellationToken,
    ) -> tuple[PdfImageAnalysis, ...]:
        raw_images = {}
        mask_parents: dict[ObjectId, list[ObjectId]] = {}

        for item in pdf.objects:
            token.raise_if_cancelled()

            try:
                if (
                    not isinstance(item, pikepdf.Stream)
                    or item.get("/Subtype") != pikepdf.Name.Image
                    or referenced is not None
                    and item.objgen not in referenced
                ):
                    continue

                raw_images[item.objgen] = item
                mask = item.get("/SMask")

                if isinstance(mask, pikepdf.Stream):
                    mask_parents.setdefault(mask.objgen, []).append(
                        item.objgen
                    )
            except PDF_OBJECT_ERRORS as error:
                self._log_read_error("görsel listesi", error)

        budget = _SampleBudget()
        images = []

        for image_id, raw_image in raw_images.items():
            token.raise_if_cancelled()
            parents = mask_parents.get(image_id)

            if parents is None:
                size = usage.display_size(image_id)
            else:
                size = self._mask_display_size(parents, usage)

            images.append(
                self._analyze_image(
                    raw_image,
                    size,
                    parents is not None,
                    # Maske ayrıca kendi başına da çizilebilir.
                    parents is not None
                    and usage.display_size(image_id) is not None,
                    budget,
                )
            )

        return tuple(images)

    def _mask_display_size(
        self,
        parents: list[ObjectId],
        usage: PdfImageUsage,
    ) -> tuple[float, float] | None:
        """Maske, ait olduğu görselle aynı alana çizilir."""
        sizes = [usage.display_size(parent) for parent in parents]

        if None in sizes:
            return None

        return max(size[0] for size in sizes), max(size[1] for size in sizes)

    def _analyze_image(
        self,
        raw_image,
        display_size: tuple[float, float] | None,
        is_soft_mask: bool,
        is_shared_mask: bool,
        budget: "_SampleBudget",
    ) -> PdfImageAnalysis:
        number, generation = raw_image.objgen
        object_id = f"{number} {generation} R"
        context = f"object {object_id}"
        support = (
            inspect_soft_mask(raw_image)
            if is_soft_mask
            else inspect_image(raw_image)
        )
        reason = support.unsupported_reason

        if is_shared_mask and reason is None:
            reason = UnsupportedImageReason.MASK

        width_px = self._safe_int(raw_image.get("/Width"), context) or 0
        height_px = self._safe_int(raw_image.get("/Height"), context) or 0
        width, height = display_size or (None, None)

        return PdfImageAnalysis(
            object_id=object_id,
            width_px=width_px,
            height_px=height_px,
            stream_size_bytes=max(
                0, self._safe_int(raw_image.get("/Length"), context) or 0
            ),
            filters=self._filters(raw_image.get("/Filter"), context),
            color_space=self._string_or_none(
                raw_image.get("/ColorSpace"),
                context,
            ),
            bits_per_component=self._safe_int(
                raw_image.get("/BitsPerComponent"),
                context,
            ),
            has_smask="/SMask" in raw_image,
            has_mask="/Mask" in raw_image,
            is_image_mask=bool(raw_image.get("/ImageMask", False)),
            max_display_width_points=width,
            max_display_height_points=height,
            effective_dpi_x=self._effective_dpi(width_px, width),
            effective_dpi_y=self._effective_dpi(height_px, height),
            unsupported_reason=reason,
            jpeg_quality=support.jpeg_quality,
            encoding=support.encoding if reason is None else None,
            is_soft_mask=is_soft_mask,
            sample_bits_per_pixel=(
                budget.measure(raw_image, support)
                if reason is None and not is_soft_mask
                else None
            ),
        )

    def _measure_streams(
        self,
        pdf,
        file_size: int,
        referenced: set[ObjectId] | None,
        measured_images: set[ObjectId],
        token: CancellationToken,
    ) -> dict[str, int]:
        """Tahmin için stream dışı, sıkıştırılabilir, başvurusuz ve kopya
        bayt toplamları ile beklenen Flate kazancı."""
        total = compressible = unreferenced = 0
        flate_streams = []
        shareable = []

        for item in pdf.objects:
            token.raise_if_cancelled()

            try:
                if not isinstance(item, pikepdf.Stream):
                    continue

                length = max(0, int(item.get("/Length", 0)))
                total += length
                kind = str(item.get("/Type"))

                if kind in self._CONTAINER_STREAM_TYPES:
                    continue

                if (
                    referenced is not None
                    and item.objgen not in referenced
                ):
                    unreferenced += length
                    continue

                if item.get("/Subtype") != pikepdf.Name.Image:
                    if is_shareable(item):
                        shareable.append(item)
                elif item.objgen in measured_images:
                    continue

                if is_recompressible(item):
                    flate_streams.append(item)
                elif self._is_compressible(item, kind):
                    compressible += length
            except PDF_OBJECT_ERRORS as error:
                self._log_read_error("stream bilgisi", error)

        duplicates = find_duplicates(shareable, token)

        return {
            "structure_bytes": max(0, file_size - total),
            "compressible_bytes": compressible,
            "unreferenced_bytes": unreferenced,
            "flate_saving_bytes": estimate_saving(
                [
                    stream
                    for stream in flate_streams
                    if stream.objgen not in duplicates
                ],
                token,
            ),
            "duplicate_bytes": sum(
                int(stream.Length)
                for stream in shareable
                if stream.objgen in duplicates
            ),
        }

    def _is_compressible(
        self,
        stream,
        kind: str,
    ) -> bool:
        if stream.get("/Subtype") == pikepdf.Name.Image:
            return False

        if kind == "/Metadata":
            return True

        filters = self._filters(
            stream.get("/Filter"),
            "stream filtresi",
        )

        return (
            "/Filter" not in stream
            or bool(self._UNCOMPRESSED_FILTERS.intersection(filters))
        )

    def _referenced_objects(
        self,
        pdf,
        token: CancellationToken,
    ) -> set[ObjectId] | None:
        """Trailer'dan erişilen dolaylı nesneler. Okunamayan nesne
        varsa hiçbir şey başvurusuz sayılamaz; None döner."""
        referenced: set[ObjectId] = set()
        pending = [pdf.trailer]

        try:
            while pending:
                token.raise_if_cancelled()
                item = pending.pop()

                if item.is_indirect:
                    if item.objgen in referenced:
                        continue

                    referenced.add(item.objgen)

                if isinstance(item, pikepdf.Array):
                    children = item
                elif isinstance(
                    item,
                    (pikepdf.Dictionary, pikepdf.Stream),
                ):
                    children = item.values()
                else:
                    continue

                pending.extend(
                    child
                    for child in children
                    if isinstance(child, pikepdf.Object)
                )
        except PDF_OBJECT_ERRORS as error:
            self._log_read_error("nesne başvuruları", error)
            return None

        return referenced

    def _filters(
        self,
        value,
        context: str,
    ) -> tuple[str, ...]:
        if value is None:
            return ()

        items = (
            value
            if isinstance(value, pikepdf.Array)
            else (value,)
        )

        try:
            return tuple(
                str(item)
                for item in items
            )
        except PDF_OBJECT_ERRORS as error:
            self._log_read_error(
                f"{context}, filtre adı",
                error,
            )
            return ()

    def _safe_int(
        self,
        value,
        context: str,
    ) -> int | None:
        if value is None:
            return None

        try:
            return int(value)
        except (TypeError, ValueError) as error:
            self._log_read_error(
                f"{context}, tam sayı alanı",
                error,
            )
            return None

    def _string_or_none(
        self,
        value,
        context: str,
    ) -> str | None:
        if value is None:
            return None

        try:
            return str(value)
        except PDF_OBJECT_ERRORS as error:
            self._log_read_error(
                f"{context}, renk uzayı",
                error,
            )
            return None

    def _log_read_error(
        self,
        context: str,
        error: Exception,
    ) -> None:
        # Dosya yolu ve belge içeriği loglanmaz.
        logger.warning(
            "PDF verisi okunamadı (%s): %s",
            context,
            type(error).__name__,
        )

    def _validate_source(
        self,
        source_path: Path,
    ) -> None:
        if not source_path.exists():
            raise FileNotFoundError(
                f"PDF bulunamadı: {source_path}"
            )

        if not source_path.is_file():
            raise ValueError(
                "Kaynak bir dosya olmalıdır."
            )

        if source_path.suffix.lower() != ".pdf":
            raise ValueError(
                "Yalnızca PDF dosyaları analiz edilebilir."
            )

    def _effective_dpi(
        self,
        pixel_size: int,
        display_points: float | None,
    ) -> float | None:
        if (
            pixel_size <= 0
            or display_points is None
            or display_points <= 0
        ):
            return None

        return round(
            pixel_size
            * 72.0
            / display_points,
            2,
        )
