import errno
import logging
import random
from dataclasses import replace
from pathlib import Path

import pytest

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.application.compression.estimate import (
    PdfCompressionEstimate,
)
from pdf_reme.application.compression.options import (
    CompressionProfile,
    PdfCompressionOptions,
)
from pdf_reme.application.compression.plan import (
    ImageCompressionAction,
    ImageCompressionPlan,
    PdfCompressionPlan,
)
from pdf_reme.application.compression.presets import (
    STRONG_QUALITY_FLOOR,
    get_preset_options,
    quality_floor,
)
from pdf_reme.application.compression.selection import CompressionCandidate
from pdf_reme.application.compression.target_optimizer import (
    MAX_ATTEMPTS,
    TIME_BUDGET_SECONDS,
    TargetReachability,
    TargetSizeOptimizer,
    assess_target,
    options_at,
)

# Arama, hazır profil değerlerinden bağımsız sınanır.
BALANCED = PdfCompressionOptions(
    profile=CompressionProfile.BALANCED,
    min_dpi=120,
    max_dpi=200,
    image_quality=78,
)
ORIGINAL = 20_000


def _model(options):
    """Balanced için profilde 10000, tabanda 3492 bayt."""
    return round(
        1_000
        + 9_000
        * (options.max_dpi / 200) ** 2
        * options.image_quality
        / 78
    )


def _single_image_plan(options):
    image = ImageCompressionPlan(
        object_id="1 0 R",
        action=ImageCompressionAction.DOWNSAMPLE,
        source_width_px=4_000,
        source_height_px=4_000,
        target_width_px=options.max_dpi * 10,
        target_height_px=options.max_dpi * 10,
        source_dpi=400.0,
        target_dpi=float(options.max_dpi),
        target_quality=options.image_quality,
        reason="test",
    )

    return PdfCompressionPlan((image,))


def _preview(options, plan=_single_image_plan, spread=0):
    size = _model(options)

    return plan(options), PdfCompressionEstimate(
        ORIGINAL,
        size - spread,
        size + spread,
    )


class _Attempts:
    """Aday dosyası yazan ve çağrıldığı ayarları tutan deneme."""

    def __init__(self, directory, size=_model):
        self.directory = directory
        self.size = size
        self.options = []

    def __call__(self, options):
        self.options.append(options)
        size = self.size(options)

        if size is None:
            return None

        path = self.directory / f"{len(self.options)}.pdf"
        path.write_bytes(b"x")

        return CompressionCandidate(path, size)


def _search(
    tmp_path,
    target,
    size=_model,
    options=BALANCED,
    preview=_preview,
    **search_options,
):
    attempts = _Attempts(tmp_path, size)
    result = TargetSizeOptimizer().search(
        replace(options, target_size_bytes=target),
        ORIGINAL,
        preview,
        attempts,
        **search_options,
    )

    return result, attempts


def _setting(options):
    return options.max_dpi, options.image_quality


def _severity_of(options):
    return (BALANCED.max_dpi - options.max_dpi) / (
        BALANCED.max_dpi - BALANCED.min_dpi
    )


@pytest.mark.parametrize(
    ("profile", "floor"),
    [
        (CompressionProfile.LIGHT, 75),
        (CompressionProfile.BALANCED, 60),
        (CompressionProfile.STRONG, 45),
    ],
)
def test_severity_interpolates_from_profile_to_floor(profile, floor):
    options = get_preset_options(profile)

    assert quality_floor(options) == floor
    assert options_at(options, 0.0) == options

    strongest = options_at(options, 1.0)
    assert strongest.max_dpi == strongest.min_dpi == options.min_dpi
    assert strongest.image_quality == floor

    middle = options_at(options, 0.5)
    assert middle.max_dpi == round((options.max_dpi + options.min_dpi) / 2)
    assert middle.image_quality == round((options.image_quality + floor) / 2)


def test_custom_quality_is_never_lowered():
    options = PdfCompressionOptions(
        profile=CompressionProfile.CUSTOM,
        min_dpi=72,
        max_dpi=300,
        image_quality=83,
    )

    assert quality_floor(options) == 83

    for step in range(101):
        attempted = options_at(options, step / 100)
        assert attempted.image_quality == 83
        assert options.min_dpi <= attempted.max_dpi <= options.max_dpi


def test_custom_quality_is_lowered_only_with_permission():
    options = PdfCompressionOptions(
        profile=CompressionProfile.CUSTOM,
        min_dpi=72,
        max_dpi=300,
        image_quality=83,
        allow_quality_reduction=True,
    )

    assert options_at(options, 0.0).image_quality == 83
    assert options_at(options, 1.0).image_quality == STRONG_QUALITY_FLOOR


def test_permission_does_not_change_the_ready_made_profiles():
    options = replace(BALANCED, allow_quality_reduction=True)

    assert quality_floor(options) == quality_floor(BALANCED)


@pytest.mark.parametrize("profile", [CompressionProfile.BALANCED, CompressionProfile.CUSTOM])
def test_floor_never_raises_the_requested_quality(profile):
    options = replace(
        BALANCED,
        profile=profile,
        image_quality=40,
        allow_quality_reduction=True,
    )

    assert quality_floor(options) == 40
    assert options_at(options, 1.0).image_quality == 40


def test_first_attempt_is_the_lightest_setting_estimated_to_fit(tmp_path):
    target = 6_000

    result, attempts = _search(tmp_path, target)

    first = attempts.options[0]
    assert _model(first) <= target
    lighter = options_at(BALANCED, _severity_of(first) - 0.01)
    assert _model(lighter) > target
    assert result.attempt_count == 1
    assert target * 0.95 <= result.candidate.size_bytes <= target
    assert not result.floor_reached


@pytest.mark.parametrize("factor", [0.7, 1.3])
def test_wrong_estimate_is_corrected_with_more_attempts(tmp_path, factor):
    target = 6_000

    result, attempts = _search(
        tmp_path,
        target,
        size=lambda options: round(_model(options) * factor),
    )

    assert 1 < result.attempt_count == len(attempts.options) <= MAX_ATTEMPTS
    assert target * 0.95 <= result.candidate.size_bytes <= target


def test_reaching_at_the_profile_setting_stops_the_search(tmp_path):
    result, attempts = _search(tmp_path, ORIGINAL - 1)

    assert attempts.options == [
        replace(BALANCED, target_size_bytes=ORIGINAL - 1)
    ]
    assert result.candidate.severity == 0.0


def test_estimate_above_target_goes_straight_to_the_floor(tmp_path):
    target = 3_000

    result, attempts = _search(tmp_path, target)

    assert [_severity_of(options) for options in attempts.options] == [1.0]
    assert result.candidate.size_bytes == 3_492
    assert result.candidate.size_bytes - target == 492
    assert result.floor_reached


def test_floor_is_tried_after_two_misses(tmp_path):
    # Tahmin hep iyimser: her deneme hedefi az farkla kaçırır.
    result, attempts = _search(
        tmp_path,
        6_000,
        size=lambda options: max(6_001, round(_model(options) * 1.01)),
    )

    assert result.attempt_count == 3
    assert _severity_of(attempts.options[-1]) == 1.0
    assert result.floor_reached


def test_identical_plans_are_compressed_once(tmp_path):
    empty = PdfCompressionPlan(())

    result, attempts = _search(
        tmp_path,
        1_000,
        preview=lambda options: _preview(options, plan=lambda _: empty),
    )

    assert result.attempt_count == len(attempts.options) == 1
    assert result.floor_reached


def test_no_plan_is_attempted_twice(tmp_path):
    def coarse(options):
        return _single_image_plan(options_at(BALANCED, _bucket(options)))

    def _bucket(options):
        return round(_severity_of(options) * 3) / 3

    _, attempts = _search(
        tmp_path,
        6_000,
        size=lambda options: _model(options) * 2,
        preview=lambda options: _preview(options, plan=coarse),
    )

    plans = [coarse(options) for options in attempts.options]
    assert len(set(plans)) == len(plans)


def test_estimated_fit_is_still_verified(tmp_path):
    """Kötümser tahmin tabanı gösterse de gerçek boyut esas alınır."""
    result, _ = _search(
        tmp_path,
        3_000,
        size=lambda options: _model(options) // 4,
    )

    assert result.attempt_count > 1
    assert result.candidate.size_bytes <= 3_000
    assert result.candidate.severity < 1.0


@pytest.mark.parametrize("seed", range(200))
def test_hostile_sizes_stay_bounded_and_follow_selection(tmp_path, seed):
    """Şiddetle büyüyebilen, rastgele boyutlar ve geçersiz denemeler."""
    generator = random.Random(seed)
    sizes = {}

    def size(options):
        value = generator.choice(
            [None, generator.randrange(1, 2 * ORIGINAL)]
        )
        sizes[_setting(options)] = value

        return value

    target = generator.randrange(1, ORIGINAL)

    result, attempts = _search(tmp_path, target, size=size)

    assert result.attempt_count == len(attempts.options) <= MAX_ATTEMPTS
    assert len(sizes) == len(attempts.options)
    valid = {key: value for key, value in sizes.items() if value is not None}
    reaching = [key for key, value in valid.items() if value <= target]
    floor = _setting(options_at(BALANCED, 1.0))

    if not valid:
        assert result.candidate is None
        assert not result.floor_reached
        assert list(tmp_path.iterdir()) == []
        return

    if reaching:
        # En az kayıplı, yani DPI ve kalitesi en yüksek başarılı deneme.
        assert result.candidate.size_bytes == valid[max(reaching)]
        assert not result.floor_reached
    else:
        assert result.candidate.size_bytes == min(valid.values())
        # "Ulaşılamadı" yalnızca taban denendikten sonra söylenir.
        assert floor in sizes
        assert result.floor_reached is (floor in valid)

    assert list(tmp_path.iterdir()) == [result.candidate.path]


def test_invalid_attempt_counts_and_search_continues(tmp_path):
    calls = []

    def first_fails(options):
        calls.append(options)

        return None if len(calls) == 1 else _model(options)

    result, _ = _search(tmp_path, 6_000, size=first_fails)

    assert result.attempt_count == len(calls) > 1
    assert result.candidate.size_bytes <= 6_000


def test_only_invalid_attempts_give_no_candidate(tmp_path):
    result, attempts = _search(tmp_path, 6_000, size=lambda options: None)

    assert result.candidate is None
    assert result.attempt_count <= MAX_ATTEMPTS
    assert any(_severity_of(options) == 1.0 for options in attempts.options)
    assert not result.floor_reached


@pytest.mark.parametrize(
    "error",
    [
        OSError(errno.ENOSPC, "disk dolu"),
        CompressionError(CompressionErrorReason.PERMISSION_DENIED, "izin"),
        CompressionCancelled(),
    ],
    ids=["disk", "permission", "cancelled"],
)
def test_attempt_errors_are_not_treated_as_invalid_candidates(error):
    calls = []

    def fail(options):
        calls.append(options)
        raise error

    with pytest.raises(type(error)) as raised:
        TargetSizeOptimizer().search(
            replace(BALANCED, target_size_bytes=6_000),
            ORIGINAL,
            _preview,
            fail,
        )

    assert raised.value is error
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("seconds_per_attempt", "expected"),
    [(TIME_BUDGET_SECONDS, 1), (TIME_BUDGET_SECONDS * 2, 1), (150, 2)],
)
def test_no_attempt_starts_after_the_time_budget(
    tmp_path,
    seconds_per_attempt,
    expected,
):
    now = 0

    def slow(options):
        nonlocal now
        now += seconds_per_attempt

        return 15_000

    attempts = _Attempts(tmp_path, slow)
    result = TargetSizeOptimizer(clock=lambda: now).search(
        replace(BALANCED, target_size_bytes=6_000),
        ORIGINAL,
        _preview,
        attempts,
    )

    assert result.attempt_count == expected
    assert result.candidate.size_bytes == 15_000


def test_floor_is_not_claimed_when_time_runs_out(tmp_path):
    clock = iter([0, TIME_BUDGET_SECONDS])

    result = TargetSizeOptimizer(clock=lambda: next(clock)).search(
        replace(BALANCED, target_size_bytes=6_000),
        ORIGINAL,
        _preview,
        _Attempts(tmp_path, lambda options: 15_000),
    )

    assert result.attempt_count == 1
    assert not result.floor_reached


def test_cancellation_is_not_a_kind_of_handled_error():
    # Motor ve doğrulayıcı bu türleri yakalayıp işe devam eder.
    assert not issubclass(
        CompressionCancelled,
        (ValueError, TypeError, AttributeError, OSError, RuntimeError),
    )


def test_cancelled_token_stops_before_any_attempt(tmp_path):
    token = CancellationToken()
    token.cancel()

    with pytest.raises(CompressionCancelled):
        _search(tmp_path, 6_000, cancellation=token)

    assert list(tmp_path.iterdir()) == []


def test_cancel_during_an_attempt_prevents_the_next(tmp_path):
    token = CancellationToken()
    calls = []

    def cancel(options):
        calls.append(options)
        token.cancel()

        return 15_000

    with pytest.raises(CompressionCancelled):
        _search(tmp_path, 6_000, size=cancel, cancellation=token)

    assert len(calls) == 1


def test_undeletable_candidate_does_not_stop_the_search(
    tmp_path,
    monkeypatch,
    caplog,
):
    def locked(*args, **kwargs):
        raise PermissionError(errno.EACCES, "kilitli")

    monkeypatch.setattr(Path, "unlink", locked)

    with caplog.at_level(logging.WARNING):
        result, _ = _search(
            tmp_path,
            6_000,
            size=lambda options: round(_model(options) * 1.3),
        )

    assert result.candidate.size_bytes <= 6_000
    assert "Geçici aday silinemedi" in caplog.text


def test_search_requires_a_target(tmp_path):
    with pytest.raises(ValueError, match="Hedef"):
        TargetSizeOptimizer().search(
            BALANCED,
            ORIGINAL,
            _preview,
            _Attempts(tmp_path),
        )


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        (10_000, TargetReachability.ALREADY_MET),
        (20_000, TargetReachability.ALREADY_MET),
        (6_000, TargetReachability.LIKELY),
        (5_999, TargetReachability.UNCERTAIN),
        (4_000, TargetReachability.UNCERTAIN),
        (3_999, TargetReachability.UNLIKELY),
    ],
)
def test_target_reachability(target, expected):
    estimate = PdfCompressionEstimate(10_000, 4_000, 6_000)

    assert assess_target(estimate, target) == expected


def _raster_model(options):
    """Piksel sayısı ve kaliteyle orantılı: profilde 10000 bayt."""
    return round(
        10_000 * (options.max_dpi / 200) ** 2 * options.image_quality / 78
    )


def _search_raster(
    tmp_path,
    target,
    size=_raster_model,
    options=BALANCED,
    deadline=None,
    cancellation=None,
):
    attempts = _Attempts(tmp_path, size)
    optimizer = TargetSizeOptimizer()
    result = optimizer.search_raster(
        replace(options, target_size_bytes=target),
        ORIGINAL,
        attempts,
        optimizer.new_deadline() if deadline is None else deadline,
        cancellation,
    )

    return result, attempts


def test_raster_without_a_target_uses_the_profile_setting_once(tmp_path):
    result, attempts = _search_raster(tmp_path, None)

    assert attempts.options == [BALANCED]
    assert result.candidate.severity == 0.0
    assert result.attempt_count == 1
    assert not result.floor_reached


def test_raster_stops_when_the_first_attempt_fits(tmp_path):
    result, _ = _search_raster(tmp_path, 10_000)

    assert result.attempt_count == 1
    assert result.candidate.size_bytes == 10_000
    assert not result.floor_reached


def test_raster_second_attempt_is_predicted_from_the_first(tmp_path):
    result, attempts = _search_raster(tmp_path, 5_000)

    assert result.attempt_count == 2
    assert 0 < _severity_of(attempts.options[-1]) < 1
    assert 4_000 < result.candidate.size_bytes <= 5_000
    assert not result.floor_reached


def test_raster_goes_to_the_floor_when_the_prediction_misses(tmp_path):
    result, attempts = _search_raster(
        tmp_path,
        5_000,
        size=lambda options: max(5_001, _raster_model(options)),
    )

    assert result.attempt_count == len(attempts.options) == 3
    assert _severity_of(attempts.options[-1]) == 1.0
    assert result.floor_reached
    assert [path.name for path in tmp_path.iterdir()] == [
        result.candidate.path.name
    ]


def test_raster_floor_follows_a_failed_first_attempt(tmp_path):
    result, attempts = _search_raster(
        tmp_path,
        5_000,
        size=lambda options: (
            None
            if options.max_dpi == BALANCED.max_dpi
            else _raster_model(options)
        ),
    )

    assert [_severity_of(options) for options in attempts.options] == [0, 1]
    assert result.candidate.severity == 1.0
    assert not result.floor_reached


def test_raster_does_not_repeat_identical_settings(tmp_path):
    fixed = replace(BALANCED, min_dpi=200, max_dpi=200, image_quality=40)

    result, attempts = _search_raster(
        tmp_path,
        1,
        size=lambda options: 15_000,
        options=fixed,
    )

    assert len({_setting(options) for options in attempts.options}) == len(
        attempts.options
    )
    assert result.floor_reached


def test_raster_does_not_start_after_the_deadline(tmp_path):
    result, attempts = _search_raster(tmp_path, 5_000, deadline=0)

    assert attempts.options == []
    assert result.candidate is None
    assert not result.floor_reached


def test_raster_search_is_cancellable(tmp_path):
    token = CancellationToken()
    token.cancel()

    with pytest.raises(CompressionCancelled):
        _search_raster(tmp_path, 5_000, cancellation=token)

    assert list(tmp_path.iterdir()) == []
