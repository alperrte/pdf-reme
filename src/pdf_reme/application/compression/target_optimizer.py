"""Hedef boyutu en az kayıpla karşılayan sıkıştırma ayarını arar.

Şiddet 0 profilin kendisi, 1 ise kalite ve DPI tabanıdır.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.compression.estimate import (
    PdfCompressionEstimate,
)
from pdf_reme.application.compression.options import (
    PdfCompressionOptions,
)
from pdf_reme.application.compression.plan import (
    PdfCompressionPlan,
)
from pdf_reme.application.compression.presets import quality_floor
from pdf_reme.application.compression.selection import (
    CompressionCandidate,
    is_within_target,
    select_candidate,
)

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
# Süre dolunca yeni deneme başlatılmaz; süren deneme kesilmez.
TIME_BUDGET_SECONDS = 300
# Hedefi bu oranda dolduran aday için daha az kayıplısı aranmaz.
TARGET_FILL_RATIO = 0.95
SEVERITY_STEPS = 100

Preview = Callable[
    [PdfCompressionOptions],
    tuple[PdfCompressionPlan, PdfCompressionEstimate],
]
# Geçerli aday üretilemezse None döner.
Attempt = Callable[[PdfCompressionOptions], CompressionCandidate | None]


class TargetReachability(str, Enum):
    ALREADY_MET = "already_met"
    LIKELY = "likely"
    UNCERTAIN = "uncertain"
    UNLIKELY = "unlikely"


@dataclass(frozen=True)
class TargetSearchResult:
    # Diskte bırakılan tek aday; geçerli deneme yoksa None.
    candidate: CompressionCandidate | None
    attempt_count: int
    # Taban ayarı da ölçüldü ve hedefe ulaşılamadı.
    floor_reached: bool


def options_at(
    options: PdfCompressionOptions,
    severity: float,
) -> PdfCompressionOptions:
    return replace(
        options,
        max_dpi=_interpolate(options.max_dpi, options.min_dpi, severity),
        image_quality=_interpolate(
            options.image_quality,
            quality_floor(options),
            severity,
        ),
    )


def assess_target(
    floor_estimate: PdfCompressionEstimate,
    target_size_bytes: int,
) -> TargetReachability:
    """`floor_estimate`, şiddeti 1 olan planın tahminidir."""
    if is_within_target(
        floor_estimate.original_size_bytes,
        target_size_bytes,
    ):
        return TargetReachability.ALREADY_MET

    if is_within_target(
        floor_estimate.estimated_max_size_bytes,
        target_size_bytes,
    ):
        return TargetReachability.LIKELY

    if is_within_target(
        floor_estimate.estimated_min_size_bytes,
        target_size_bytes,
    ):
        return TargetReachability.UNCERTAIN

    return TargetReachability.UNLIKELY


class TargetSizeOptimizer:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock

    def search(
        self,
        options: PdfCompressionOptions,
        original_size: int,
        preview: Preview,
        attempt: Attempt,
        cancellation: CancellationToken | None = None,
    ) -> TargetSearchResult:
        """En fazla MAX_ATTEMPTS deneme yapar. `preview` ucuz olmalıdır;
        her şiddet adımı için çağrılır. Elenen aday dosyaları silinir."""
        target = options.target_size_bytes

        if target is None:
            raise ValueError("Hedef dosya boyutu belirtilmelidir.")

        token = cancellation or CancellationToken()
        plan_keys, estimates = self._preview_steps(options, preview, token)
        tried: set[tuple] = set()
        # Arama, son ıskalayan ile son başaran adım arasında sürer.
        missed_step, reached_step = -1, len(plan_keys)
        best = None
        # Gerçek boyutun tahmine oranı.
        correction = 1.0
        attempt_count = miss_count = 0
        floor_measured = False
        deadline = self._clock() + TIME_BUDGET_SECONDS

        while attempt_count < MAX_ATTEMPTS and (
            not attempt_count or self._clock() < deadline
        ):
            token.raise_if_cancelled()
            # Aynı planı veren şiddetler aynı çıktıyı üretir.
            untried = [
                step
                for step in range(missed_step + 1, reached_step)
                if plan_keys[step] not in tried
            ]

            if not untried:
                break

            reached = reached_step < len(plan_keys)

            # Taban denenmeden "ulaşılamadı" denmez.
            if not reached and (
                miss_count >= 2 or attempt_count == MAX_ATTEMPTS - 1
            ):
                step = untried[-1]
            else:
                step = self._next_step(
                    untried,
                    estimates,
                    target / correction,
                    reached,
                )

            severity = step / SEVERITY_STEPS
            tried.add(plan_keys[step])
            attempt_count += 1
            candidate = attempt(options_at(options, severity))

            if candidate is None:
                continue

            candidate = replace(candidate, severity=severity)
            floor_measured |= plan_keys[step] == plan_keys[-1]
            correction = candidate.size_bytes / estimates[step]
            best = self._keep_one(original_size, target, best, candidate)

            if not is_within_target(candidate.size_bytes, target):
                missed_step = step
                miss_count += 1
                continue

            reached_step = step

            if candidate.size_bytes >= target * TARGET_FILL_RATIO:
                break

        return TargetSearchResult(
            candidate=best,
            attempt_count=attempt_count,
            floor_reached=floor_measured
            and not is_within_target(best.size_bytes, target),
        )

    def new_deadline(self) -> float:
        return self._clock() + TIME_BUDGET_SECONDS

    def search_raster(
        self,
        options: PdfCompressionOptions,
        original_size: int,
        attempt: Attempt,
        deadline: float,
        cancellation: CancellationToken | None = None,
    ) -> TargetSearchResult:
        """En fazla üç raster denemesi yapar: profil ayarı, onun boyutundan
        kestirilen ayar ve taban. Hedef yoksa tek deneme yapılır."""
        target = options.target_size_bytes
        token = cancellation or CancellationToken()
        tried: set[tuple[int, int]] = set()
        best = None
        attempt_count = 0
        step = 0

        while step is not None and self._clock() < deadline:
            token.raise_if_cancelled()
            settings = options_at(options, step / SEVERITY_STEPS)
            tried.add(_raster_key(settings))
            attempt_count += 1
            candidate = attempt(settings)

            if candidate is not None:
                candidate = replace(candidate, severity=step / SEVERITY_STEPS)
                best = (
                    candidate
                    if target is None
                    else self._keep_one(original_size, target, best, candidate)
                )

            if target is None or (
                candidate is not None
                and is_within_target(candidate.size_bytes, target)
            ):
                break

            step = self._next_raster_step(options, step, candidate, tried)

        floor = _raster_key(options_at(options, 1.0))

        return TargetSearchResult(
            candidate=best,
            attempt_count=attempt_count,
            floor_reached=target is not None
            and floor in tried
            and (best is None or not is_within_target(best.size_bytes, target)),
        )

    def _next_raster_step(
        self,
        options: PdfCompressionOptions,
        step: int,
        candidate: CompressionCandidate | None,
        tried: set[tuple[int, int]],
    ) -> int | None:
        """JPEG boyutu piksel sayısı ve kaliteyle kabaca orantılıdır. İlk
        deneme ölçülemediyse veya kestirim ıskaladıysa tabana geçilir."""
        following = SEVERITY_STEPS

        if step == 0 and candidate is not None:
            for later in range(1, SEVERITY_STEPS):
                settings = options_at(options, later / SEVERITY_STEPS)
                predicted = (
                    candidate.size_bytes
                    * (settings.max_dpi / options.max_dpi) ** 2
                    * (settings.image_quality / options.image_quality)
                )

                if predicted <= options.target_size_bytes:
                    following = later
                    break

        settings = options_at(options, following / SEVERITY_STEPS)

        return None if _raster_key(settings) in tried else following

    def _preview_steps(
        self,
        options: PdfCompressionOptions,
        preview: Preview,
        token: CancellationToken,
    ) -> tuple[list[tuple], list[int]]:
        """Her adımın değiştireceği görseller ve tahmini boyutu."""
        plan_keys = []
        estimates = []

        for step in range(SEVERITY_STEPS + 1):
            token.raise_if_cancelled()
            plan, estimate = preview(
                options_at(options, step / SEVERITY_STEPS)
            )
            plan_keys.append(
                tuple(
                    (
                        image.object_id,
                        image.target_width_px,
                        image.target_height_px,
                        image.target_quality,
                    )
                    for image in plan.images
                    if image.changes_image
                )
            )
            estimates.append(estimate.estimated_midpoint_bytes)

        return plan_keys, estimates

    def _next_step(
        self,
        untried: list[int],
        estimates: list[int],
        estimate_limit: float,
        reached: bool,
    ) -> int:
        """Düzeltilmiş tahmini hedefe sığan en az kayıplı adım. Yoksa
        hedef daha önce karşılandıysa aralık ikiye bölünür, aksi halde
        en güçlü ayara geçilir."""
        predicted = next(
            (step for step in untried if estimates[step] <= estimate_limit),
            None,
        )

        if predicted is not None:
            return predicted

        return untried[len(untried) // 2] if reached else untried[-1]

    def _keep_one(
        self,
        original_size: int,
        target: int,
        best: CompressionCandidate | None,
        candidate: CompressionCandidate,
    ) -> CompressionCandidate:
        """Yayınlanabilecek adayı tutar, diğerinin dosyasını siler."""
        if best is None:
            return candidate

        # Kazancı yetersiz iki adaydan küçüğü tutulur.
        kept = select_candidate(
            original_size,
            (best, candidate),
            target,
        ) or min(best, candidate, key=lambda item: item.size_bytes)
        discarded = candidate if kept is best else best

        try:
            discarded.path.unlink(missing_ok=True)
        except OSError as error:
            # Çalışma klasörüyle birlikte yeniden denenir.
            logger.warning(
                "Geçici aday silinemedi: %s",
                type(error).__name__,
            )

        return kept


def _raster_key(
    options: PdfCompressionOptions,
) -> tuple[int, int]:
    """Raster çıktıyı belirleyen ayarlar."""
    return options.max_dpi, options.image_quality


def _interpolate(
    start: int,
    end: int,
    ratio: float,
) -> int:
    return round(start + (end - start) * ratio)
