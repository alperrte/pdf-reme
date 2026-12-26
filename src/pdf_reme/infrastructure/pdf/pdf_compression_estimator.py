from pdf_reme.application.compression.estimate import (
    PdfCompressionEstimate,
)
from pdf_reme.application.compression.plan import (
    ImageCompressionPlan,
    PdfCompressionPlan,
)
from pdf_reme.application.compression.selection import (
    MIN_SAVINGS_RATIO,
)
from pdf_reme.application.pdf_analysis import (
    ImageEncoding,
    ImageSample,
    PageSample,
    PdfAnalysisResult,
    PdfImageAnalysis,
)
from pdf_reme.infrastructure.pdf.pdf_image_optimizer import (
    MAX_RECOMPRESSED_RATIO,
    MAX_RESIZED_RATIO,
)
from pdf_reme.infrastructure.pdf.pdf_image_sampling import (
    quantization_scale,
    sampled_bits_per_pixel,
)

# (alt, üst) çarpan.
_Spread = tuple[float, float]


class PdfCompressionEstimator:
    """Plan uygulanınca oluşacak dosya boyutunun aralığını verir.

    Ağır görsellerin boyutu ölçülen örneklerinden, kalanların boyutu bu
    örneklerle düzeltilen bir modelden hesaplanır. Aralıkların genişliği
    gerçek belgelerde motorun ürettiği boyutlardan belirlendi:
    docs/benchmarks/v1.4.md."""

    _OTHER_SPREAD = (0.98, 1.02)
    # Küçük belgelerde sabit yapının (xref, trailer) payı.
    _OTHER_SLACK_BYTES = 512
    # Örneklenen Flate kazancının gerçekleşen payı.
    _FLATE_SAVING_SHARE = (1.3, 0.7)

    _SAMPLED_SPREAD = (0.86, 1.16)
    # Aynı türden örneklere göre düzeltilen görsel.
    _CORRECTED_SPREAD = (0.75, 1.35)

    # Örneksiz model: yeni/eski boyut =
    # piksel oranı ^ a * (kaynak / hedef ölçek) ^ b
    _AREA_EXPONENT = 0.78
    _QUALITY_EXPONENT = 0.72
    # JPEG'in görsel küçüldükçe küçülmeyen başlığı ve tabloları.
    _HEADER_BYTES = 500
    _IMAGE_SPREAD = (0.74, 1.28)
    # Yoğun (gürültülü) görseller modelden çok daha fazla küçülebiliyor.
    _DENSE_BITS_PER_PIXEL = 3.0
    _DENSE_IMAGE_SPREAD = (0.36, 1.28)
    # Kaynak kalitesi ölçülemezse tipik bir değer ve daha geniş aralık.
    _ASSUMED_SOURCE_QUALITY = 85
    _UNKNOWN_QUALITY_SPREAD = (0.05, 1.40)
    _JPX_SPREAD = (0.50, 2.50)
    # Örnek sayfalardan belgenin tamamına yayılan tahminin ek payı.
    _PAGE_SAMPLE_SPREAD = (0.85, 1.20)

    def estimate(
        self,
        analysis: PdfAnalysisResult,
        plan: PdfCompressionPlan,
    ) -> PdfCompressionEstimate:
        original_size = analysis.file_size_bytes

        if original_size <= 0:
            raise ValueError(
                "PDF dosya boyutu sıfırdan büyük olmalıdır."
            )

        ranges = [
            self._estimate_other_bytes(analysis),
            *self._estimate_images(analysis, plan),
        ]
        minimum, maximum = (sum(bounds) for bounds in zip(*ranges))

        # Kazanç eşiğin altında kalırsa kaynak korunur: tavan orijinaldir.
        if maximum > original_size * (1 - MIN_SAVINGS_RATIO):
            maximum = original_size

        estimated_max = max(1, round(maximum))
        estimate = PdfCompressionEstimate(
            original_size_bytes=original_size,
            estimated_min_size_bytes=max(
                1,
                min(round(minimum), estimated_max),
            ),
            estimated_max_size_bytes=estimated_max,
        )

        if analysis.page_sample is None:
            return estimate

        return self._extrapolate(estimate, analysis.page_sample)

    def _extrapolate(
        self,
        estimate: PdfCompressionEstimate,
        sample: PageSample,
    ) -> PdfCompressionEstimate:
        """Örnek sayfaların tahminini belgenin tamamına yayar."""
        low, high = self._PAGE_SAMPLE_SPREAD
        original_size, minimum, maximum = (
            min(
                max(1, round(sample.whole_size(size) * factor)),
                sample.source_size_bytes,
            )
            for size, factor in (
                (estimate.original_size_bytes, high),
                (estimate.estimated_min_size_bytes, low),
                (estimate.estimated_max_size_bytes, high),
            )
        )

        return PdfCompressionEstimate(original_size, minimum, maximum)

    def _estimate_other_bytes(
        self,
        analysis: PdfAnalysisResult,
    ) -> tuple[float, float]:
        """Görsel dışında kalanlar."""
        other = analysis.other_bytes

        if other is None:
            other = (
                analysis.file_size_bytes - analysis.total_image_stream_bytes
            )
            return other, other

        minimum, maximum = (
            other * factor - analysis.flate_saving_bytes * share
            for factor, share in zip(
                self._OTHER_SPREAD, self._FLATE_SAVING_SHARE
            )
        )

        return (
            minimum - self._OTHER_SLACK_BYTES,
            maximum + self._OTHER_SLACK_BYTES,
        )

    def _estimate_images(
        self,
        analysis: PdfAnalysisResult,
        plan: PdfCompressionPlan,
    ) -> list[tuple[float, float]]:
        plans = {
            image_plan.object_id: image_plan
            for image_plan in plan.images
            if image_plan.changes_image
        }
        ranges = []
        rest = []
        # Kodlama türü -> örneklenen ve modelin verdiği toplam boyut.
        totals: dict[ImageEncoding | None, tuple[float, float]] = {}

        for image in analysis.images:
            image_plan = plans.get(image.object_id)

            if image_plan is None:
                ranges.append((_kept_size(image),) * 2)
            elif image.sample is None or image_plan.target_quality is None:
                rest.append((image, image_plan))
            else:
                size = self._sampled_size(image.sample, image_plan)
                sampled, modelled = totals.get(image.encoding, (0, 0))
                totals[image.encoding] = (
                    sampled + size,
                    modelled + self._modelled_size(image, image_plan)[0],
                )
                ranges.append(
                    self._bounds(image, image_plan, size, self._SAMPLED_SPREAD)
                )

        for image, image_plan in rest:
            size, spread = self._modelled_size(image, image_plan)

            if image.encoding in totals and not image.is_soft_mask:
                sampled, modelled = totals[image.encoding]
                size *= sampled / modelled
                spread = self._CORRECTED_SPREAD

            ranges.append(self._bounds(image, image_plan, size, spread))

        return ranges

    def _bounds(
        self,
        image: PdfImageAnalysis,
        image_plan: ImageCompressionPlan,
        size: float,
        spread: _Spread,
    ) -> tuple[float, float]:
        """Optimizer yeterince küçülmeyen sonucu atıp kaynağı korur."""
        limit = image.stream_size_bytes * (
            MAX_RESIZED_RATIO
            if image_plan.resizes_image
            else MAX_RECOMPRESSED_RATIO
        )
        minimum, maximum = (
            bound if bound <= limit else _kept_size(image)
            for bound in (size * factor for factor in spread)
        )

        return minimum, maximum

    def _sampled_size(
        self,
        sample: ImageSample,
        image_plan: ImageCompressionPlan,
    ) -> float:
        pixels = image_plan.target_width_px * image_plan.target_height_px
        scale = image_plan.target_width_px / image_plan.source_width_px

        return (
            pixels
            * sampled_bits_per_pixel(sample, scale, image_plan.target_quality)
            / 8
        )

    def _modelled_size(
        self,
        image: PdfImageAnalysis,
        image_plan: ImageCompressionPlan,
    ) -> tuple[float, _Spread]:
        area_ratio = (
            image_plan.target_width_px
            * image_plan.target_height_px
            / (image_plan.source_width_px * image_plan.source_height_px)
        )
        quality, spread = self._source_quality(image)
        ratio = area_ratio**self._AREA_EXPONENT

        # Kalitesi olmayan plan (saydamlık maskesi) kayıpsız kodlanır.
        if image_plan.target_quality is not None:
            ratio *= (
                quantization_scale(quality)
                / quantization_scale(image_plan.target_quality)
            ) ** self._QUALITY_EXPONENT

        return (
            self._HEADER_BYTES
            + max(0, image.stream_size_bytes - self._HEADER_BYTES) * ratio,
            spread,
        )

    def _source_quality(
        self,
        image: PdfImageAnalysis,
    ) -> tuple[int, _Spread]:
        if image.jpeg_quality is not None:
            return (
                image.jpeg_quality,
                self._DENSE_IMAGE_SPREAD
                if image.bits_per_pixel >= self._DENSE_BITS_PER_PIXEL
                else self._IMAGE_SPREAD,
            )

        return (
            self._ASSUMED_SOURCE_QUALITY,
            self._JPX_SPREAD
            if image.encoding == ImageEncoding.JPX
            else self._UNKNOWN_QUALITY_SPREAD,
        )


def _kept_size(image: PdfImageAnalysis) -> int:
    if image.kept_size_bytes is None:
        return image.stream_size_bytes

    return image.kept_size_bytes
