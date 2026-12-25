import logging
from dataclasses import replace
from pathlib import Path

import pikepdf
from pikepdf import ObjectStreamMode

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.progress import (
    CompressionStage,
    StepCallback,
)
from pdf_reme.application.pdf_analysis import (
    PdfAnalysisResult,
    PdfImageAnalysis,
    UnsupportedImageReason,
)
from pdf_reme.infrastructure.pdf.pdf_image_sampling import (
    sample_images,
)
from pdf_reme.infrastructure.pdf.pdf_image_support import (
    inspect_image,
    inspect_soft_mask,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import (
    PDF_OBJECT_ERRORS,
    ObjectId,
    PdfImageUsage,
)
from pdf_reme.infrastructure.pdf.pdf_stream_deduplicator import (
    deduplicate_streams,
)
from pdf_reme.infrastructure.pdf.pdf_stream_optimizer import (
    estimate_saving,
    is_recompressible,
)
from pdf_reme.infrastructure.pdf.pdf_structure_compression_engine import (
    object_stream_mode,
)
from pdf_reme.infrastructure.pdf.pdf_structure_size import (
    packed_streams_size,
    packed_structure_size,
)

logger = logging.getLogger(__name__)

# Analizin sayfa ve görsel adımlarının bittiği oranlar.
_PAGES_SHARE = 0.5
_IMAGES_DONE_SHARE = 0.8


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
        measure_sizes: bool = True,
    ) -> PdfAnalysisResult:
        """`measure_sizes` False ise boyut tahmini için gereken, belgenin
        büyüklüğüyle uzayan ölçümler yapılmaz."""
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
                    measure_sizes,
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
        measure_sizes: bool,
    ) -> PdfAnalysisResult:
        # Yalnızca bellekteki belge değişir. Motor da kopyaları baştan
        # birleştirir; ortak görsel, çizildiği en büyük boyuta göre planlanır.
        merged = deduplicate_streams(pdf, token)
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

        if referenced is None:
            referenced = {
                item.objgen
                for item in pdf.objects
                if isinstance(item, pikepdf.Object)
            } - merged.keys()

        images = self._analyze_images(
            pdf, usage, referenced, token, measure_sizes
        )

        if progress is not None:
            progress(CompressionStage.ANALYZING, _IMAGES_DONE_SHARE)

        sizes = {"images": images}

        if measure_sizes:
            sizes = self._measure_streams(pdf, referenced, images, token)

        return PdfAnalysisResult(
            source_path=source_path,
            file_size_bytes=file_size,
            **sizes,
            page_count=len(pdf.pages),
            text_page_count=text_page_count,
            vector_page_count=vector_page_count,
        )

    def _analyze_images(
        self,
        pdf,
        usage: PdfImageUsage,
        referenced: set[ObjectId],
        token: CancellationToken,
        measure: bool,
    ) -> tuple[PdfImageAnalysis, ...]:
        raw_images = {}
        mask_parents: dict[ObjectId, list[ObjectId]] = {}

        for item in pdf.objects:
            token.raise_if_cancelled()

            try:
                if (
                    not isinstance(item, pikepdf.Stream)
                    or item.get("/Subtype") != pikepdf.Name.Image
                    or item.objgen not in referenced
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
                )
            )

        samples = (
            sample_images(
                images,
                lambda object_id: raw_images[_object_key(object_id)],
                token,
            )
            if measure
            else {}
        )

        return tuple(
            replace(image, sample=samples.get(image.object_id))
            for image in images
        )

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
        )

    def _measure_streams(
        self,
        pdf,
        referenced: set[ObjectId],
        images: tuple[PdfImageAnalysis, ...],
        token: CancellationToken,
    ) -> dict:
        """Tahmin için görsel dışında kalanların kayıttan sonraki yeri,
        beklenen Flate kazancı ve açık görsellerin kayıttaki boyutu."""
        # Yeniden kodlanacak görselin kazancı görsel tahminine yazılır.
        optimizable = {
            _object_key(image.object_id)
            for image in images
            if image.unsupported_reason is None
        }
        metadata = pdf.Root.get("/Metadata")
        root_metadata = (
            metadata.objgen if isinstance(metadata, pikepdf.Stream) else None
        )
        kept = 0
        flate_streams = []
        compressible = []
        open_images = {}

        for item in pdf.objects:
            token.raise_if_cancelled()

            try:
                if (
                    not isinstance(item, pikepdf.Stream)
                    or str(item.get("/Type")) in self._CONTAINER_STREAM_TYPES
                    or item.objgen not in referenced
                ):
                    continue

                is_image = item.get("/Subtype") == pikepdf.Name.Image

                if (
                    # Belgenin kendi XMP verisi açık bırakılır.
                    item.objgen != root_metadata
                    and self._is_compressible(item)
                ):
                    if is_image:
                        open_images[item.objgen] = item
                    else:
                        compressible.append(item)

                    continue

                if not is_image:
                    kept += max(0, int(item.get("/Length", 0)))

                if (
                    item.objgen not in optimizable
                    and is_recompressible(item)
                ):
                    flate_streams.append(item)
            except PDF_OBJECT_ERRORS as error:
                self._log_read_error("stream bilgisi", error)

        structure = packed_structure_size(
            pdf,
            referenced,
            object_stream_mode(pdf) == ObjectStreamMode.generate,
            token,
        )

        return {
            "other_bytes": kept
            + structure
            + packed_streams_size(compressible, token),
            "flate_saving_bytes": estimate_saving(flate_streams, token),
            "images": tuple(
                self._with_kept_size(image, open_images, token)
                for image in images
            ),
        }

    def _with_kept_size(
        self,
        image: PdfImageAnalysis,
        open_images: dict[ObjectId, pikepdf.Stream],
        token: CancellationToken,
    ) -> PdfImageAnalysis:
        """Değiştirilmeyen görselin kayıttan sonra kaplayacağı yerle."""
        key = _object_key(image.object_id)

        if key in open_images:
            return replace(
                image,
                kept_size_bytes=packed_streams_size([open_images[key]], token),
            )

        return image

    def _is_compressible(
        self,
        stream,
    ) -> bool:
        if stream.get("/Type") == pikepdf.Name.Metadata:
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
