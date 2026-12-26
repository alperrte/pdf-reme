import logging
from collections import Counter, deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from enum import Enum
from pathlib import Path

import pikepdf
from pikepdf import Name, Stream

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.engine_result import (
    StructureCompressionResult,
)
from pdf_reme.application.compression.optimization import (
    ImageOptimizationResult,
)
from pdf_reme.application.compression.plan import (
    ImageCompressionAction,
    ImageCompressionPlan,
    PdfCompressionPlan,
)
from pdf_reme.application.compression.progress import (
    CompressionStage,
    StepCallback,
)
from pdf_reme.application.pdf_analysis import (
    ImageEncoding,
    UnsupportedImageReason,
)
from pdf_reme.infrastructure.pdf.pdf_image_optimizer import (
    MAX_DECODED_PIXELS,
    PdfImageOptimizer,
    decoded_pixels,
)
from pdf_reme.infrastructure.pdf.pdf_image_support import (
    base_color_space,
    inspect_image,
    inspect_soft_mask,
    read_image_source,
)
from pdf_reme.infrastructure.pdf.pdf_output_validator import (
    PdfOutputValidator,
)
from pdf_reme.infrastructure.pdf.pdf_source import (
    check_source_file,
    open_compressible_source,
)
from pdf_reme.infrastructure.pdf.pdf_stream_deduplicator import (
    deduplicate_streams,
)
from pdf_reme.infrastructure.pdf.pdf_stream_optimizer import (
    FlateCache,
    recompress_streams,
    worker_count,
    write_png_predicted,
)

logger = logging.getLogger(__name__)

# Adımın görsel ve akış işleme payları; kalanı yazma ve doğrulamadır.
_IMAGES_SHARE = 0.5
_STREAMS_SHARE = 0.3
# PDF/A-1, nesne akışlarına izin vermez; bildirim XMP'de durur.
_PDFA_1_MARKERS = (b'pdfaid:part="1"', b"pdfaid:part='1'", b"pdfaid:part>1<")
_IMAGE_ERRORS = (
    pikepdf.PdfError,
    AttributeError,
    MemoryError,
    OSError,
    TypeError,
    ValueError,
)


class _ImageOutcome(Enum):
    CHANGED = "changed"
    RESIZED = "resized"
    SKIPPED = "skipped"
    WITHIN_LIMITS = "within_limits"
    NO_GAIN = "no_gain"
    UNSUPPORTED = "unsupported"


class PdfStructureCompressionEngine:
    def __init__(
        self,
        image_optimizer: PdfImageOptimizer | None = None,
        validator: PdfOutputValidator | None = None,
    ) -> None:
        self._image_optimizer = (
            image_optimizer
            or PdfImageOptimizer()
        )
        self._validator = (
            validator
            or PdfOutputValidator()
        )

    def apply(
        self,
        source_path: str | Path,
        candidate_path: str | Path,
        plan: PdfCompressionPlan,
        cancellation: CancellationToken | None = None,
        progress: StepCallback | None = None,
        flate_cache: FlateCache | None = None,
    ) -> StructureCompressionResult:
        """Doğrulanmış adayı henüz var olmayan candidate_path'e
        yazar; hata olursa adayı siler. Yayınlamaz. Aynı kaynağın
        denemeleri `flate_cache`i paylaşabilir."""
        source = Path(source_path)
        candidate = Path(candidate_path)
        token = cancellation or CancellationToken()

        self._validate_paths(
            source,
            candidate,
        )

        try:
            with open_compressible_source(source) as pdf:
                # Kopyalar ayrı boyutlara küçültülmesin diye plan da
                # birleşmiş belgeden çıkarılır.
                merged = deduplicate_streams(pdf, token)
                outcomes, changed_ids = self._optimize_images(
                    pdf,
                    plan,
                    token,
                    progress,
                )
                recompress_streams(
                    pdf,
                    {} if flate_cache is None else flate_cache,
                    token,
                    self._streams_progress(progress),
                    skipped=changed_ids,
                )
                # Yeniden sıkıştırma da eş akışlar ortaya çıkarabilir.
                deduplicate_streams(pdf, token)

                token.raise_if_cancelled()
                candidate.parent.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                pdf.save(
                    candidate,
                    object_stream_mode=object_stream_mode(pdf),
                    compress_streams=True,
                    # XMP metadata olduğu gibi korunur.
                    fix_metadata_version=False,
                )

            if progress is not None:
                progress(
                    CompressionStage.VALIDATING,
                    _IMAGES_SHARE + _STREAMS_SHARE,
                )

            self._validator.validate_structure(
                source,
                candidate,
                changed_ids.union(
                    copy
                    for copy, survivor in merged.items()
                    if survivor in changed_ids
                ),
                token,
            )
        except BaseException:
            self._remove_candidate(candidate)
            raise

        return StructureCompressionResult(
            output_path=candidate,
            original_size_bytes=(
                source.stat().st_size
            ),
            output_size_bytes=(
                candidate.stat().st_size
            ),
            planned_image_count=(
                plan.image_count
            ),
            changed_image_count=(
                outcomes[_ImageOutcome.CHANGED]
                + outcomes[_ImageOutcome.RESIZED]
            ),
            resized_image_count=(
                outcomes[_ImageOutcome.RESIZED]
            ),
            skipped_image_count=(
                outcomes[_ImageOutcome.SKIPPED]
                + outcomes[_ImageOutcome.WITHIN_LIMITS]
                + outcomes[_ImageOutcome.NO_GAIN]
            ),
            unsupported_image_count=(
                outcomes[_ImageOutcome.UNSUPPORTED]
            ),
            within_limits_image_count=outcomes[_ImageOutcome.WITHIN_LIMITS],
            no_gain_image_count=outcomes[_ImageOutcome.NO_GAIN],
        )

    def _streams_progress(
        self,
        progress: StepCallback | None,
    ) -> Callable[[float], None] | None:
        if progress is None:
            return None

        return lambda fraction: progress(
            CompressionStage.COMPRESSING,
            _IMAGES_SHARE + _STREAMS_SHARE * fraction,
        )

    def _optimize_images(
        self,
        pdf: pikepdf.Pdf,
        plan: PdfCompressionPlan,
        token: CancellationToken,
        progress: StepCallback | None,
    ) -> tuple[Counter, set[tuple[int, int]]]:
        """Sonuç sayaçları ve verisi değişen görsel kimlikleri."""
        outcomes: Counter = Counter()
        changed_ids: set[tuple[int, int]] = set()
        workers = worker_count()
        executor = ThreadPoolExecutor(workers)
        # (görsel, bellekte tutacağı piksel, hesap)
        pending: deque = deque()
        held = 0

        def finish_oldest() -> None:
            nonlocal held
            raw_image, pixels, future = pending.popleft()
            held -= pixels
            outcome = self._apply_result(raw_image, future.result)
            outcomes[outcome] += 1

            if outcome in (_ImageOutcome.CHANGED, _ImageOutcome.RESIZED):
                changed_ids.add(raw_image.objgen)

        try:
            for index, image_plan in enumerate(plan.images):
                token.raise_if_cancelled()

                if progress is not None:
                    progress(
                        CompressionStage.COMPRESSING,
                        _IMAGES_SHARE * index / plan.image_count,
                    )

                # pikepdf nesnelerine yalnızca bu iş parçacığından erişilir.
                prepared = self._prepare_image(pdf, image_plan)

                if isinstance(prepared, _ImageOutcome):
                    outcomes[prepared] += 1
                    continue

                raw_image, source, pixels = prepared

                # Aynı anda açılan görsellerin toplam pikseli sınırlıdır.
                while pending and (
                    held + pixels > MAX_DECODED_PIXELS
                    or len(pending) >= workers * 2
                ):
                    token.raise_if_cancelled()
                    finish_oldest()

                held += pixels
                pending.append(
                    (
                        raw_image,
                        pixels,
                        executor.submit(
                            self._image_optimizer.optimize,
                            source,
                            image_plan,
                        ),
                    )
                )
                del source, prepared

            while pending:
                token.raise_if_cancelled()
                finish_oldest()
        finally:
            executor.shutdown(cancel_futures=True)

        return outcomes, changed_ids

    def _prepare_image(
        self,
        pdf: pikepdf.Pdf,
        plan: ImageCompressionPlan,
    ) -> tuple | _ImageOutcome:
        """(görsel, kodlayıcı girdisi, açılacak piksel) veya işlenmeden
        belli olan sonuç."""
        if plan.action == ImageCompressionAction.KEEP:
            return (
                _ImageOutcome.WITHIN_LIMITS
                if plan.within_limits
                else _ImageOutcome.SKIPPED
            )

        try:
            number, generation, _ = plan.object_id.split()
            raw_image = pdf.get_object(int(number), int(generation))

            if (
                not isinstance(raw_image, Stream)
                or raw_image.get("/Subtype") != Name.Image
            ):
                return _ImageOutcome.SKIPPED

            support = (
                inspect_soft_mask(raw_image)
                if plan.target_quality is None
                else inspect_image(raw_image)
            )

            if support.unsupported_reason == UnsupportedImageReason.UNREADABLE:
                logger.warning(
                    "Görsel atlandı (object %s): %s",
                    plan.object_id,
                    support.error_name,
                )
                return _ImageOutcome.SKIPPED

            if support.unsupported_reason is not None:
                return _ImageOutcome.UNSUPPORTED

            pixels = decoded_pixels(
                support.encoding,
                (raw_image.Width, raw_image.Height),
                (plan.target_width_px, plan.target_height_px),
            )

            if pixels > MAX_DECODED_PIXELS:
                logger.warning(
                    "Görsel atlandı (object %s): çok büyük.",
                    plan.object_id,
                )
                return _ImageOutcome.SKIPPED

            return raw_image, read_image_source(raw_image, support), pixels
        except _IMAGE_ERRORS as error:
            _log_skipped(plan.object_id, error)
            return _ImageOutcome.SKIPPED

    def _apply_result(
        self,
        raw_image,
        get_result: Callable[[], ImageOptimizationResult],
    ) -> _ImageOutcome:
        try:
            result = get_result()
        except _IMAGE_ERRORS as error:
            number, generation = raw_image.objgen
            _log_skipped(f"{number} {generation} R", error)
            return _ImageOutcome.SKIPPED

        if not result.changed:
            return _ImageOutcome.NO_GAIN

        color_space = base_color_space(raw_image)

        if color_space != raw_image.ColorSpace:
            # Palet çözüldü: örnekler artık taban renk uzayındadır.
            raw_image.ColorSpace = color_space

            if "/Decode" in raw_image:
                del raw_image.Decode

        if result.encoding == ImageEncoding.JPEG:
            raw_image.write(result.data, filter=Name.DCTDecode)
        else:
            write_png_predicted(
                raw_image,
                result.data,
                result.components,
                result.width_px,
            )

        raw_image.Width = result.width_px
        raw_image.Height = result.height_px
        raw_image.BitsPerComponent = 8

        return (
            _ImageOutcome.RESIZED if result.resized else _ImageOutcome.CHANGED
        )

    def _remove_candidate(
        self,
        candidate: Path,
    ) -> None:
        try:
            candidate.unlink(missing_ok=True)
        except OSError as error:
            # Asıl hatayı gölgelememek için yalnızca loglanır.
            logger.warning(
                "Geçici dosya silinemedi: %s (%s)",
                candidate,
                type(error).__name__,
            )

    def _validate_paths(
        self,
        source: Path,
        candidate: Path,
    ) -> None:
        check_source_file(source)

        if candidate.suffix.lower() != ".pdf":
            raise ValueError(
                "Çıktı dosyası PDF olmalıdır."
            )

        if (
            source.resolve()
            == candidate.resolve()
        ):
            raise ValueError(
                "Kaynak PDF üzerine doğrudan yazılamaz."
            )

        if candidate.exists():
            raise FileExistsError(
                f"Çıktı dosyası zaten var: {candidate}"
            )


def _log_skipped(object_id: str, error: Exception) -> None:
    logger.warning(
        "Görsel atlandı (object %s): %s",
        object_id,
        type(error).__name__,
    )


def object_stream_mode(pdf: pikepdf.Pdf) -> pikepdf.ObjectStreamMode:
    """PDF/A-1 nesne akışlarına izin vermez."""
    metadata = pdf.Root.get("/Metadata")

    try:
        packet = (
            metadata.read_bytes() if isinstance(metadata, Stream) else b""
        )
    except pikepdf.PdfError:
        packet = b""

    if any(marker in packet for marker in _PDFA_1_MARKERS):
        return pikepdf.ObjectStreamMode.disable

    return pikepdf.ObjectStreamMode.generate
