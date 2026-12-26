from pdf_reme.application.compression.options import (
    PdfCompressionOptions,
)
from pdf_reme.application.compression.plan import (
    WITHIN_DPI_LIMIT,
    ImageCompressionAction,
    ImageCompressionPlan,
    PdfCompressionPlan,
)
from pdf_reme.application.pdf_analysis import (
    ImageEncoding,
    PdfAnalysisResult,
    PdfImageAnalysis,
)


class AdaptiveCompressionPlanner:
    # Sınırı çok az aşan görseli yeniden örneklemek, kazandırdığından
    # çok bulanıklaştırır.
    DPI_TOLERANCE = 1.05
    # Daha düşük bir farkta yeniden kodlama, kazancına
    # değmeyen bir kalite kaybı olur.
    RECOMPRESS_QUALITY_MARGIN = 3
    # Bundan sıkı JPEG 2000 görsel JPEG'e çevrilince küçülmez.
    MIN_JPX_BITS_PER_PIXEL = 0.5
    MIN_SAMPLES_STREAM_BYTES = 1024

    def create_plan(
        self,
        analysis: PdfAnalysisResult,
        options: PdfCompressionOptions,
    ) -> PdfCompressionPlan:
        plans = tuple(
            self._plan_image(
                image=image,
                options=options,
            )
            for image in analysis.images
        )

        return PdfCompressionPlan(
            images=plans
        )

    def _plan_image(
        self,
        image: PdfImageAnalysis,
        options: PdfCompressionOptions,
    ) -> ImageCompressionPlan:
        if image.unsupported_reason is not None:
            return self._keep(
                image=image,
                reason=(
                    f"unsupported_{image.unsupported_reason.value}"
                ),
            )

        if (
            image.width_px <= 0
            or image.height_px <= 0
        ):
            return self._keep(
                image=image,
                reason="invalid_image_dimensions",
            )

        source_dpi = self._effective_dpi(
            image
        )

        if (
            source_dpi is not None
            and source_dpi > options.max_dpi * self.DPI_TOLERANCE
            and self._would_shrink(image, source_dpi, options)
        ):
            return self._downsample(
                image=image,
                source_dpi=source_dpi,
                options=options,
            )

        # DPI bilinmese de aynı piksel boyutunda kodlanabilir.
        if self._is_worth_recompressing(image, options):
            return self._recompress(
                image=image,
                source_dpi=source_dpi,
                options=options,
            )

        return self._keep(
            image=image,
            reason=(
                "effective_dpi_unknown"
                if source_dpi is None
                else WITHIN_DPI_LIMIT
            ),
            source_dpi=source_dpi,
        )

    def _would_shrink(
        self,
        image: PdfImageAnalysis,
        source_dpi: float,
        options: PdfCompressionOptions,
    ) -> bool:
        scale = options.max_dpi / source_dpi

        return (
            round(image.width_px * scale) < image.width_px
            or round(image.height_px * scale) < image.height_px
        )

    def _downsample(
        self,
        image: PdfImageAnalysis,
        source_dpi: float,
        options: PdfCompressionOptions,
    ) -> ImageCompressionPlan:
        target_dpi = float(
            options.max_dpi
        )

        # min_dpi burada doğrudan kullanılmıyor çünkü
        # baseline adaptive plan yalnız max DPI üstündeki
        # görüntüleri güvenli şekilde aşağı çeker.
        #
        # min_dpi, Target Size Optimizer aşamasında
        # ne kadar aşağı inebileceğimizin kalite tabanı olacak.

        scale = (
            target_dpi
            / source_dpi
        )

        target_width = max(
            1,
            round(
                image.width_px * scale
            ),
        )

        target_height = max(
            1,
            round(
                image.height_px * scale
            ),
        )

        return ImageCompressionPlan(
            object_id=image.object_id,
            action=(
                ImageCompressionAction.DOWNSAMPLE
            ),
            source_width_px=image.width_px,
            source_height_px=image.height_px,
            target_width_px=target_width,
            target_height_px=target_height,
            source_dpi=source_dpi,
            target_dpi=target_dpi,
            target_quality=(
                None
                if image.is_soft_mask
                else options.image_quality
            ),
            reason="effective_dpi_above_maximum",
        )

    def _is_worth_recompressing(
        self,
        image: PdfImageAnalysis,
        options: PdfCompressionOptions,
    ) -> bool:
        # Saydamlık maskesi yalnızca kayıpsız kodlanır; aynı boyutta
        # bunu akış optimizer'ı yapar.
        if image.is_soft_mask:
            return False

        if image.encoding == ImageEncoding.JPEG:
            return (
                image.jpeg_quality is not None
                and image.jpeg_quality
                >= options.image_quality
                + self.RECOMPRESS_QUALITY_MARGIN
            )

        if image.encoding == ImageEncoding.JPX:
            return (
                image.bits_per_pixel
                >= self.MIN_JPX_BITS_PER_PIXEL
            )

        return (
            image.encoding == ImageEncoding.SAMPLES
            and image.stream_size_bytes
            >= self.MIN_SAMPLES_STREAM_BYTES
        )

    def _recompress(
        self,
        image: PdfImageAnalysis,
        source_dpi: float | None,
        options: PdfCompressionOptions,
    ) -> ImageCompressionPlan:
        return ImageCompressionPlan(
            object_id=image.object_id,
            action=ImageCompressionAction.RECOMPRESS,
            source_width_px=image.width_px,
            source_height_px=image.height_px,
            target_width_px=image.width_px,
            target_height_px=image.height_px,
            source_dpi=source_dpi,
            target_dpi=source_dpi,
            target_quality=options.image_quality,
            reason="source_quality_above_target",
        )

    def _keep(
        self,
        image: PdfImageAnalysis,
        reason: str,
        source_dpi: float | None = None,
    ) -> ImageCompressionPlan:
        if source_dpi is None:
            source_dpi = self._effective_dpi(
                image
            )

        return ImageCompressionPlan(
            object_id=image.object_id,
            action=ImageCompressionAction.KEEP,
            source_width_px=image.width_px,
            source_height_px=image.height_px,
            target_width_px=image.width_px,
            target_height_px=image.height_px,
            source_dpi=source_dpi,
            target_dpi=source_dpi,
            target_quality=None,
            reason=reason,
        )

    def _effective_dpi(
        self,
        image: PdfImageAnalysis,
    ) -> float | None:
        values = [
            value
            for value in (
                image.effective_dpi_x,
                image.effective_dpi_y,
            )
            if value is not None
            and value > 0
        ]

        if not values:
            return None

        # En düşük ekseni kullanmak bilinçli:
        # bir eksen zaten düşük DPI ise uniform resize
        # o ekseni gereğinden fazla düşürmemeli.
        return min(values)
