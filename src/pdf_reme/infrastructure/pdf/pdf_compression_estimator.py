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
    PdfAnalysisResult,
    PdfImageAnalysis,
)
from pdf_reme.infrastructure.pdf.pdf_image_optimizer import (
    SAMPLE_QUALITY,
)


class PdfCompressionEstimator:
    """Plan uygulanınca oluşacak dosya boyutunun aralığını verir."""

    # Katsayıların tümü, 1450 gerçek PDF ile Hafif ve Güçlü profilde motorun
    # ürettiği çıktı boyutlarına göre kalibre edildi. Çiftler (alt, üst).

    # Stream dışı baytlardan object stream kaydı sonrası kalan oran.
    _STRUCTURE_RATIO = (0.03, 0.80)
    # Sıkıştırılmamış stream'lerden Flate sonrası kalan oran.
    _COMPRESSIBLE_RATIO = (0.35, 0.90)
    # Örneklenen Flate kazancı sapabilir: alt sınır iki katını, üst sınır
    # yarısını düşer.
    _FLATE_SAVING_SHARE = (2.0, 0.5)
    # Küçük dosyalarda object stream ve xref'in sabit maliyeti oranı aşar.
    _CONTAINER_OVERHEAD_BYTES = 200

    # Yeni/eski boyut = piksel oranı ^ a * (kaynak / hedef ölçek) ^ b
    _AREA_EXPONENT = 0.78
    _QUALITY_EXPONENT = 0.72
    _QUALITY_SCALE_OFFSET = 10
    _IMAGE_SPREAD = (0.74, 1.28)
    # Yoğun (gürültülü) görseller modelden çok daha fazla küçülebiliyor.
    _DENSE_BITS_PER_PIXEL = 3.0
    _DENSE_IMAGE_SPREAD = (0.36, 1.28)
    # Kaynak kalitesi ölçülemezse tipik bir değer ve daha geniş aralık.
    _ASSUMED_SOURCE_QUALITY = 85
    _UNKNOWN_QUALITY_SPREAD = (0.05, 1.40)
    # Yalnızca orta bölümü ölçülen ham görsel.
    _SAMPLED_SPREAD = (0.30, 2.50)
    _JPX_SPREAD = (0.50, 2.50)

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

        other_bytes = max(
            0,
            original_size
            - analysis.structure_bytes
            - analysis.compressible_bytes
            - analysis.unreferenced_bytes
            - analysis.duplicate_bytes
            - analysis.total_image_stream_bytes,
        )
        minimum, maximum = (
            other_bytes
            + analysis.structure_bytes * structure_ratio
            + analysis.compressible_bytes * compressible_ratio
            - analysis.flate_saving_bytes * saving_share
            for structure_ratio, compressible_ratio, saving_share in zip(
                self._STRUCTURE_RATIO,
                self._COMPRESSIBLE_RATIO,
                self._FLATE_SAVING_SHARE,
            )
        )
        maximum = min(
            maximum + self._CONTAINER_OVERHEAD_BYTES,
            other_bytes
            + analysis.structure_bytes
            + analysis.compressible_bytes,
        )
        changes = {
            image_plan.object_id: image_plan
            for image_plan in plan.images
            if image_plan.changes_image
        }

        for image in analysis.images:
            image_min, image_max = self._estimate_image_size(
                image,
                changes.get(image.object_id),
            )
            minimum += image_min
            maximum += image_max

        # Kazanç eşiğin altında kalırsa kaynak korunur: tavan orijinaldir.
        if maximum > original_size * (1 - MIN_SAVINGS_RATIO):
            maximum = original_size

        estimated_max = max(1, round(maximum))

        return PdfCompressionEstimate(
            original_size_bytes=original_size,
            estimated_min_size_bytes=max(
                1,
                min(round(minimum), estimated_max),
            ),
            estimated_max_size_bytes=estimated_max,
        )

    def _estimate_image_size(
        self,
        image: PdfImageAnalysis,
        image_plan: ImageCompressionPlan | None,
    ) -> tuple[float, float]:
        size = image.stream_size_bytes

        if image_plan is None:
            return size, size

        area_ratio = (
            image_plan.target_width_px
            * image_plan.target_height_px
            / (image_plan.source_width_px * image_plan.source_height_px)
        )
        reference, quality, spread = self._reference(image)
        ratio = area_ratio**self._AREA_EXPONENT

        # Kalitesi olmayan plan (saydamlık maskesi) kayıpsız kodlanır.
        if image_plan.target_quality is not None:
            ratio *= (
                self._quantization_scale(quality)
                / self._quantization_scale(image_plan.target_quality)
            ) ** self._QUALITY_EXPONENT

        # Optimizer büyüyen sonucu atıp kaynağı korur.
        minimum, maximum = (
            min(size, reference * ratio * factor)
            for factor in spread
        )

        return minimum, maximum

    def _reference(
        self,
        image: PdfImageAnalysis,
    ) -> tuple[float, int, tuple[float, float]]:
        """Görselin bilinen bir JPEG kalitesindeki boyutu, o kalite ve
        tahminin aralığı."""
        size = image.stream_size_bytes

        if image.jpeg_quality is not None:
            return (
                size,
                image.jpeg_quality,
                self._DENSE_IMAGE_SPREAD
                if image.bits_per_pixel >= self._DENSE_BITS_PER_PIXEL
                else self._IMAGE_SPREAD,
            )

        if image.sample_bits_per_pixel is not None:
            pixels = image.width_px * image.height_px

            return (
                pixels * image.sample_bits_per_pixel / 8,
                SAMPLE_QUALITY,
                self._SAMPLED_SPREAD,
            )

        return (
            size,
            self._ASSUMED_SOURCE_QUALITY,
            self._JPX_SPREAD
            if image.encoding == ImageEncoding.JPX
            else self._UNKNOWN_QUALITY_SPREAD,
        )

    def _quantization_scale(
        self,
        quality: int,
    ) -> float:
        """IJG kalite değerinin quantization tablosu ölçeği (%)."""
        scale = 5000 / quality if quality < 50 else 200 - 2 * quality

        return scale + self._QUALITY_SCALE_OFFSET
