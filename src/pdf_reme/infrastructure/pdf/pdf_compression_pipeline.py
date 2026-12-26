"""Kaynaktan yayınlanmış çıktıya kadar sıkıştırma akışı."""

import itertools
import logging
import shutil
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import pikepdf

from pdf_reme.application.color_mode import (
    ColorConversionSummary,
    ColorMode,
)
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.engine_result import (
    StructureCompressionResult,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.application.compression.estimate import (
    PdfCompressionEstimate,
)
from pdf_reme.application.compression.options import (
    PdfCompressionOptions,
)
from pdf_reme.application.compression.planner import (
    AdaptiveCompressionPlanner,
)
from pdf_reme.application.compression.presets import raster_options
from pdf_reme.application.compression.progress import (
    CompressionStage,
    ProgressCallback,
    ProgressTracker,
    StepCallback,
)
from pdf_reme.application.compression.result import (
    CompressionForecast,
    CompressionOutcome,
)
from pdf_reme.application.compression.selection import (
    CompressionCandidate,
    OriginalPreservedReason,
    is_within_target,
    select_candidate,
)
from pdf_reme.application.compression.target_optimizer import (
    TargetSearchResult,
    TargetSizeOptimizer,
    assess_target,
    options_at,
)
from pdf_reme.application.pdf_analysis import PageSample, PdfAnalysisResult
from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher
from pdf_reme.infrastructure.pdf.pdf_analysis_service import (
    PdfAnalysisService,
)
from pdf_reme.infrastructure.pdf.pdf_compression_estimator import (
    PdfCompressionEstimator,
)
from pdf_reme.infrastructure.pdf.pdf_output_validator import (
    PdfOutputValidator,
)
from pdf_reme.infrastructure.pdf.pdf_page_sampler import write_page_sample
from pdf_reme.infrastructure.pdf.pdf_raster_compressor import (
    PdfRasterCompressor,
)
from pdf_reme.infrastructure.pdf.pdf_source import (
    check_source_file,
    ensure_source_unchanged,
    open_compressible_source,
    source_fingerprint,
    source_rejected,
)
from pdf_reme.infrastructure.pdf.pdf_stream_optimizer import FlateCache
from pdf_reme.infrastructure.pdf.pdf_structure_compression_engine import (
    PdfStructureCompressionEngine,
)

logger = logging.getLogger(__name__)

# Örnek sayfaların kestirdiği boyut kaynağın bu katına ulaşırsa raster
# denenmez: metin ağırlıklı belgede görüntü kaynaktan büyük olur.
RASTER_SKIP_RATIO = 1.5
# İlerleme dilimleri: istenirse renk dönüşümü, analiz, denemeler, yayın.
_CONVERSION_END = 0.5
_ANALYSIS_SHARE = 0.1
_ATTEMPTS_END = 0.9
# Ardından deneme gelebiliyorsa kalan dilimin bu payı harcanır: deneme
# sayısı önceden bilinmediği için çubuk her denemede kalanın yarısını alır.
_OPEN_ATTEMPT_SHARE = 0.5
# Bu nedenlerle düşen raster denemesi yapı adayını etkilemez.
_RASTER_FAILURES = (
    CompressionErrorReason.OUTPUT_INVALID,
    CompressionErrorReason.RASTER_UNAVAILABLE,
)


class PdfCompressionPipeline:
    """Kaynağı sıkıştırır; kazanç yoksa orijinali aynen yayınlar.
    Hedef boyut verildiyse aday, denemelerle aranır. Renk dönüşümü
    istendiyse önce o yapılır ve sıkıştırma dönüştürülen belgeden başlar."""

    def __init__(self) -> None:
        self._analysis_service = PdfAnalysisService()
        self._planner = AdaptiveCompressionPlanner()
        self._engine = PdfStructureCompressionEngine()
        self._estimator = PdfCompressionEstimator()
        self._optimizer = TargetSizeOptimizer()
        self._raster_compressor = PdfRasterCompressor()
        self._validator = PdfOutputValidator()
        self._publisher = OutputPublisher()

    def compress(
        self,
        source_path: str | Path,
        output_path: str | Path,
        options: PdfCompressionOptions,
        cancellation: CancellationToken | None = None,
        progress: ProgressCallback | None = None,
    ) -> CompressionOutcome:
        """İptal, yayın başlayana kadar CompressionCancelled yükseltir
        ve çıktı bırakmaz; başlamış yayın tamamlanır. Yayından sonra
        ilerleme bildirilmez: dönüşsüz hata sahipsiz çıktı bırakmaz."""
        started = time.perf_counter()
        source = Path(source_path)
        output = Path(output_path)
        token = cancellation or CancellationToken()
        tracker = ProgressTracker(progress)

        self._validate_paths(source, output)
        token.raise_if_cancelled()

        fingerprint = source_fingerprint(source)

        # Koruma denetimi: hiçbir yol bu adımı atlayarak yayınlayamaz.
        with open_compressible_source(source) as pdf:
            page_count = len(pdf.pages)

        # Kilitli kalan bir geçici dosya, biten işi hataya çevirmesin.
        with TemporaryDirectory(
            prefix="pdf-reme-",
            ignore_cleanup_errors=True,
        ) as directory:
            workspace = Path(directory)
            base, conversion = source, None

            if options.color_mode != ColorMode.ORIGINAL:
                base, conversion = self._convert_colors(
                    source,
                    fingerprint,
                    workspace,
                    options.color_mode,
                    token,
                    tracker.step(_CONVERSION_END),
                )

            converted = conversion is not None and conversion.changed
            base_fingerprint = (
                source_fingerprint(base) if converted else fingerprint
            )
            base_size = base_fingerprint[0]
            result = selected = preserved_reason = None
            attempt_count = 0
            floor_reached = False

            if is_within_target(base_size, options.target_size_bytes):
                preserved_reason = (
                    OriginalPreservedReason.ALREADY_WITHIN_TARGET
                )
            else:
                # Yapı ve raster denemeleri süre bütçesini paylaşır.
                deadline = self._optimizer.new_deadline()
                search, result = self._create_candidate(
                    base,
                    base_fingerprint,
                    workspace,
                    options,
                    token,
                    tracker,
                )
                attempt_count = search.attempt_count
                floor_reached = search.floor_reached
                candidates = (
                    [] if search.candidate is None else [search.candidate]
                )

                if options.allow_raster_fallback and self._needs_raster(
                    base_size,
                    candidates,
                    options.target_size_bytes,
                ):
                    raster = self._create_raster_candidate(
                        base,
                        base_fingerprint,
                        workspace,
                        options,
                        deadline,
                        token,
                        tracker,
                        attempt_count,
                    )

                    if raster is not None:
                        attempt_count += raster.attempt_count
                        floor_reached = floor_reached and raster.floor_reached

                        if raster.candidate is not None:
                            candidates.append(raster.candidate)

                selected = select_candidate(
                    base_size,
                    candidates,
                    options.target_size_bytes,
                )

                if selected is None:
                    preserved_reason = (
                        OriginalPreservedReason.NO_SIGNIFICANT_GAIN
                        if candidates
                        else OriginalPreservedReason.NO_VALID_CANDIDATE
                    )

            ensure_source_unchanged(source, fingerprint)

            if selected is not None:
                chosen = selected.path
                output_size = selected.size_bytes
            elif converted:
                # Daha fazla küçülmese de istenen, rengi çevrilmiş belgedir.
                chosen, output_size = base, base_size
                preserved_reason = None
            else:
                # Kaynak değil, denetlenmiş kopyası yayınlanır: sonradan
                # değişen kaynak çıktıya yansımaz.
                chosen = workspace / "original.pdf"
                shutil.copyfile(source, chosen)
                ensure_source_unchanged(source, fingerprint)
                output_size = base_size

            tracker.report(CompressionStage.PUBLISHING, _ATTEMPTS_END)
            # Son iptal noktası: yayın ya tamamlanır ya hiç başlamaz.
            token.raise_if_cancelled()
            self._publisher.publish(chosen, output)

        rasterized = selected is not None and selected.rasterized
        # Görsel sayıları yapı denemesine aittir; görüntüye çevrilen
        # belgede hiçbiri anlam taşımaz.
        counted = None if rasterized else result

        return CompressionOutcome(
            source_path=source,
            output_path=output,
            original_size_bytes=fingerprint[0],
            output_size_bytes=output_size,
            page_count=page_count,
            profile=options.profile,
            target_size_bytes=options.target_size_bytes,
            attempt_count=attempt_count,
            floor_reached=floor_reached,
            original_preserved_reason=preserved_reason,
            rasterized=rasterized,
            changed_image_count=(
                0
                if selected is None or counted is None
                else counted.changed_image_count
            ),
            skipped_image_count=(
                0 if counted is None else counted.skipped_image_count
            ),
            unsupported_image_count=(
                0 if counted is None else counted.unsupported_image_count
            ),
            elapsed_seconds=time.perf_counter() - started,
            conversion=conversion,
            within_limits_image_count=(
                0 if counted is None else counted.within_limits_image_count
            ),
            no_gain_image_count=(
                0 if counted is None else counted.no_gain_image_count
            ),
        )

    def analyze(
        self,
        source_path: str | Path,
        cancellation: CancellationToken | None = None,
        color_mode: ColorMode = ColorMode.ORIGINAL,
    ) -> PdfAnalysisResult:
        """Kaynağı sıkıştırmanın reddedeceği nedenlerle reddeder. Renk
        dönüşümü istendiyse dönüştürülmüş geçici bir kopya incelenir."""
        source = Path(source_path)
        token = cancellation or CancellationToken()
        check_source_file(source)
        fingerprint = source_fingerprint(source)

        with open_compressible_source(source):
            pass

        if color_mode == ColorMode.ORIGINAL:
            return self._analyze(source, token)

        with TemporaryDirectory(
            prefix="pdf-reme-",
            ignore_cleanup_errors=True,
        ) as directory:
            base, conversion = self._convert_colors(
                source,
                fingerprint,
                Path(directory),
                color_mode,
                token,
                lambda stage, ratio: None,
            )

            return replace(
                self._analyze(base, token),
                source_path=source,
                conversion=conversion,
            )

    def quick_analyze(
        self,
        source_path: str | Path,
        color_mode: ColorMode,
        cancellation: CancellationToken | None = None,
    ) -> PdfAnalysisResult | None:
        """`analyze`in renk çevirirken yalnızca birkaç sayfayı inceleyen,
        sonucu yaklaşık olan hali. Örneklemek zaman kazandırmıyorsa None."""
        source = Path(source_path)
        token = cancellation or CancellationToken()
        check_source_file(source)
        fingerprint = source_fingerprint(source)

        with TemporaryDirectory(
            prefix="pdf-reme-",
            ignore_cleanup_errors=True,
        ) as directory:
            workspace = Path(directory)
            sample = workspace / "sample.pdf"

            try:
                with open_compressible_source(source) as pdf:
                    page_count = len(pdf.pages)
                    scale = write_page_sample(pdf, sample, token)
            except pikepdf.PdfError as error:
                raise source_rejected(
                    CompressionErrorReason.SOURCE_CORRUPT
                ) from error

            if scale is None:
                return None

            sample_fingerprint = source_fingerprint(sample)
            base, conversion = self._convert_colors(
                sample,
                sample_fingerprint,
                workspace,
                color_mode,
                token,
                lambda stage, ratio: None,
            )
            ensure_source_unchanged(source, fingerprint)

            return replace(
                self._analyze(base, token),
                source_path=source,
                page_count=page_count,
                conversion=replace(
                    conversion, source_size_bytes=fingerprint[0]
                ),
                page_sample=PageSample(
                    fingerprint[0], sample_fingerprint[0], scale
                ),
            )

    def forecast(
        self,
        analysis: PdfAnalysisResult,
        options: PdfCompressionOptions,
    ) -> CompressionForecast:
        """Dosyaya dokunmaz; seçenek değiştikçe yeniden çağrılabilir."""
        reachability = smallest = None

        if options.target_size_bytes is not None:
            smallest = self._estimate(analysis, options_at(options, 1.0))
            reachability = assess_target(smallest, options.target_size_bytes)

        return CompressionForecast(
            analysis,
            # Kazanç, dönüştürülen kopyaya değil kullanıcının dosyasına
            # göredir.
            replace(
                self._estimate(analysis, options),
                original_size_bytes=analysis.original_size_bytes,
            ),
            reachability,
            smallest,
        )

    def _estimate(
        self,
        analysis: PdfAnalysisResult,
        options: PdfCompressionOptions,
    ) -> PdfCompressionEstimate:
        plan = self._planner.create_plan(analysis, options)

        return self._estimator.estimate(analysis, plan)

    def _convert_colors(
        self,
        source: Path,
        fingerprint: tuple[int, int],
        workspace: Path,
        mode: ColorMode,
        token: CancellationToken,
        progress: StepCallback,
    ) -> tuple[Path, ColorConversionSummary]:
        """Sıkıştırılacak dosyayı ve dönüşümün özetini döner. Dönüşüm
        doğrulamadan geçmezse belge kendi renkleriyle kalır."""
        # NumPy yalnızca renk dönüşümü istenince yüklenir.
        from pdf_reme.infrastructure.pdf.color.color_converter import (
            PdfColorConverter,
        )

        stage = CompressionStage.CONVERTING_COLORS
        target = workspace / "converted.pdf"
        progress(stage, 0.0)

        try:
            conversion = PdfColorConverter().convert(
                source,
                target,
                mode,
                token,
                lambda ratio: progress(stage, ratio),
            )

            if conversion.changed:
                progress(CompressionStage.VALIDATING, 1.0)
                self._validator.validate_recolored(source, target, token)
        except pikepdf.PdfError as error:
            raise source_rejected(
                CompressionErrorReason.SOURCE_CORRUPT
            ) from error
        except CompressionError as error:
            if error.reason != CompressionErrorReason.OUTPUT_INVALID:
                raise

            logger.warning("Renk dönüşümü reddedildi: %s", error)

            with pikepdf.open(source) as pdf:
                conversion = ColorConversionSummary(
                    mode,
                    fingerprint[0],
                    changed=False,
                    original_color_pages=len(pdf.pages),
                )

        ensure_source_unchanged(source, fingerprint)

        return (target if conversion.changed else source), conversion

    def _validate_paths(
        self,
        source: Path,
        output: Path,
    ) -> None:
        check_source_file(source)

        if output.suffix.lower() != ".pdf":
            raise ValueError("Çıktı dosyası PDF olmalıdır.")

        # samefile, sembolik ve hard link'leri de yakalar.
        if output.exists() and output.samefile(source):
            raise ValueError("Kaynak PDF üzerine doğrudan yazılamaz.")

        self._publisher.ensure_absent(output)

    def _create_candidate(
        self,
        source: Path,
        fingerprint: tuple[int, int],
        workspace: Path,
        options: PdfCompressionOptions,
        token: CancellationToken,
        tracker: ProgressTracker,
    ) -> tuple[TargetSearchResult, StructureCompressionResult | None]:
        """Kaynağı bir kez analiz eder; hedef yoksa tek, varsa aramanın
        istediği kadar deneme yapar."""
        analysis = self._analyze(
            source,
            token,
            tracker.step(
                tracker.ratio + (1 - tracker.ratio) * _ANALYSIS_SHARE
            ),
            # Tahmini yalnızca hedef boyut araması kullanır.
            measure_sizes=options.target_size_bytes is not None,
        )
        may_retry = (
            options.target_size_bytes is not None
            or options.allow_raster_fallback
        )
        results: dict[Path, StructureCompressionResult] = {}
        # Kayıpsız akış sonuçları denemeler arasında yeniden kullanılır.
        flate_cache: FlateCache = {}
        numbers = itertools.count(1)

        def attempt(
            attempt_options: PdfCompressionOptions,
        ) -> CompressionCandidate | None:
            ensure_source_unchanged(source, fingerprint)
            number = next(numbers)
            result = self._create_structure_candidate(
                source,
                workspace / f"structure-{number}.pdf",
                analysis,
                attempt_options,
                token,
                self._attempt_step(
                    tracker,
                    CompressionStage.COMPRESSING,
                    number,
                    may_retry,
                ),
                flate_cache,
            )

            if result is None:
                return None

            results[result.output_path] = result

            return CompressionCandidate(
                result.output_path,
                result.output_size_bytes,
            )

        def preview(attempt_options: PdfCompressionOptions):
            plan = self._planner.create_plan(analysis, attempt_options)

            return plan, self._estimator.estimate(analysis, plan)

        if options.target_size_bytes is None:
            search = TargetSearchResult(
                candidate=attempt(options),
                attempt_count=1,
                floor_reached=False,
            )
        else:
            search = self._optimizer.search(
                options,
                fingerprint[0],
                preview,
                attempt,
                token,
            )

        if search.candidate is None:
            return search, None

        return search, results[search.candidate.path]

    def _needs_raster(
        self,
        original_size: int,
        candidates: list[CompressionCandidate],
        target_size: int | None,
    ) -> bool:
        """Hedef varsa karşılanmamış, yoksa kazanç sağlanamamış olmalı."""
        if target_size is None:
            return select_candidate(original_size, candidates) is None

        return not any(
            is_within_target(candidate.size_bytes, target_size)
            for candidate in candidates
        )

    def _create_raster_candidate(
        self,
        source: Path,
        fingerprint: tuple[int, int],
        workspace: Path,
        options: PdfCompressionOptions,
        deadline: float,
        token: CancellationToken,
        tracker: ProgressTracker,
        previous_attempts: int,
    ) -> TargetSearchResult | None:
        """Belge görüntüye çevrilemiyorsa veya çevrilince küçülmeyeceği
        belliyse deneme yapmadan None döner."""
        original_size = fingerprint[0]
        options = raster_options(options)
        smallest = (
            options
            if options.target_size_bytes is None
            else options_at(options, 1.0)
        )
        ensure_source_unchanged(source, fingerprint)
        tracker.report(CompressionStage.RASTERIZING, tracker.ratio)

        try:
            estimate = self._raster_compressor.estimate_size(
                source,
                smallest.max_dpi,
                smallest.image_quality,
                token,
            )
        except CompressionError as error:
            if error.reason not in _RASTER_FAILURES:
                raise

            logger.warning("Sayfalar görüntüye çevrilemedi: %s", error)
            return None

        if estimate >= original_size * RASTER_SKIP_RATIO:
            logger.info("Görüntüye çevirmek belgeyi büyütür; denenmedi.")
            return None

        numbers = itertools.count(1)

        def attempt(
            attempt_options: PdfCompressionOptions,
        ) -> CompressionCandidate | None:
            ensure_source_unchanged(source, fingerprint)
            number = next(numbers)
            candidate = workspace / f"raster-{number}.pdf"
            step = self._attempt_step(
                tracker,
                CompressionStage.RASTERIZING,
                previous_attempts + number,
                options.target_size_bytes is not None,
            )

            try:
                size = self._raster_compressor.apply(
                    source,
                    candidate,
                    attempt_options.max_dpi,
                    attempt_options.image_quality,
                    token,
                    size_limit=original_size,
                    progress=step,
                )
            except CompressionError as error:
                if error.reason not in _RASTER_FAILURES:
                    raise

                logger.warning("Raster adayı reddedildi: %s", error)
                return None

            if size is None:
                return None

            return CompressionCandidate(candidate, size, rasterized=True)

        return self._optimizer.search_raster(
            options,
            original_size,
            attempt,
            deadline,
            token,
        )

    def _attempt_step(
        self,
        tracker: ProgressTracker,
        stage: CompressionStage,
        number: int,
        may_retry: bool,
    ) -> StepCallback:
        """Denemeyi duyurur ve ona ayrılan dilimin bildiricisini döner."""
        tracker.report(stage, tracker.ratio, number)
        share = _OPEN_ATTEMPT_SHARE if may_retry else 1.0
        end = tracker.ratio + (_ATTEMPTS_END - tracker.ratio) * share

        return tracker.step(end, number)

    def _analyze(
        self,
        source: Path,
        token: CancellationToken,
        progress: StepCallback | None = None,
        measure_sizes: bool = True,
    ) -> PdfAnalysisResult:
        try:
            return self._analysis_service.analyze(
                source, token, progress, measure_sizes
            )
        except pikepdf.PdfError as error:
            raise source_rejected(
                CompressionErrorReason.SOURCE_CORRUPT
            ) from error

    def _create_structure_candidate(
        self,
        source: Path,
        candidate: Path,
        analysis: PdfAnalysisResult,
        options: PdfCompressionOptions,
        token: CancellationToken,
        progress: StepCallback,
        flate_cache: FlateCache,
    ) -> StructureCompressionResult | None:
        """Aday doğrulamadan geçmezse None döner."""
        try:
            return self._engine.apply(
                source,
                candidate,
                self._planner.create_plan(analysis, options),
                token,
                progress,
                flate_cache,
            )
        except pikepdf.PdfError as error:
            raise source_rejected(
                CompressionErrorReason.SOURCE_CORRUPT
            ) from error
        except CompressionError as error:
            if error.reason != CompressionErrorReason.OUTPUT_INVALID:
                raise

            logger.warning("Sıkıştırma adayı reddedildi: %s", error)
            return None
