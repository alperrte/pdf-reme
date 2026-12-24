from pdf_reme.application.compression.options import (
    PdfCompressionOptions,
)
from pdf_reme.application.compression.plan import (
    ImageCompressionAction,
    ImageCompressionPlan,
    PdfCompressionPlan,
)
from pdf_reme.application.pdf_analysis import (
    PdfAnalysisResult,
    PdfImageAnalysis,
)


class AdaptiveCompressionPlanner:
    # Daha düşük bir farkta yeniden kodlama, kazancına
    # değmeyen bir kalite kaybı olur.
    RECOMPRESS_QUALITY_MARGIN = 10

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
        if self._is_unsafe(image):
            return self._keep(
                image=image,
                reason="unsafe_mask_or_transparency",
            )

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

        if source_dpi is None:
            return self._keep(
                image=image,
                reason="effective_dpi_unknown",
            )

        # Yuvarlamayla boyutu değişmeyen küçültme, her çalıştırmada
        # aynı görseli yeniden kodlardı.
        if not self._would_shrink(image, source_dpi, options):
            if self._has_excess_quality(image, options):
                return self._recompress(
                    image=image,
                    source_dpi=source_dpi,
                    options=options,
                )

            return self._keep(
                image=image,
                reason="already_within_dpi_limit",
                source_dpi=source_dpi,
            )

        return self._downsample(
            image=image,
            source_dpi=source_dpi,
            options=options,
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
                options.image_quality
            ),
            reason="effective_dpi_above_maximum",
        )

    def _has_excess_quality(
        self,
        image: PdfImageAnalysis,
        options: PdfCompressionOptions,
    ) -> bool:
        return (
            image.jpeg_quality is not None
            and image.jpeg_quality
            >= options.image_quality
            + self.RECOMPRESS_QUALITY_MARGIN
        )

    def _recompress(
        self,
        image: PdfImageAnalysis,
        source_dpi: float,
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

    def _is_unsafe(
        self,
        image: PdfImageAnalysis,
    ) -> bool:
        return (
            image.has_smask
            or image.has_mask
            or image.is_image_mask
        )