from dataclasses import replace
from pathlib import Path

import pytest

from pdf_reme.application.compression.options import CompressionProfile
from pdf_reme.application.compression.result import CompressionOutcome
from pdf_reme.application.compression.selection import (
    OriginalPreservedReason,
)


def _outcome(output_size, target=None, reason=None, original=1_000):
    return CompressionOutcome(
        source_path=Path("source.pdf"),
        output_path=Path("output.pdf"),
        original_size_bytes=original,
        output_size_bytes=output_size,
        page_count=1,
        profile=CompressionProfile.BALANCED,
        target_size_bytes=target,
        attempt_count=1,
        floor_reached=False,
        original_preserved_reason=reason,
        rasterized=False,
        changed_image_count=0,
        skipped_image_count=0,
        unsupported_image_count=0,
        elapsed_seconds=0.1,
    )


def test_compressed_outcome_reports_savings():
    outcome = _outcome(667)

    assert not outcome.original_preserved
    assert outcome.saved_bytes == 333
    assert outcome.savings_percent == 33.3
    assert outcome.target_reached is None
    assert outcome.target_excess_bytes == 0


def test_preserved_original_has_no_savings():
    outcome = _outcome(
        1_000,
        reason=OriginalPreservedReason.NO_SIGNIFICANT_GAIN,
    )

    assert outcome.original_preserved
    assert outcome.saved_bytes == 0
    assert outcome.savings_percent == 0.0


@pytest.mark.parametrize(
    ("output_size", "reached", "excess"),
    [(499, True, 0), (500, True, 0), (501, False, 1)],
)
def test_target_fields(output_size, reached, excess):
    outcome = _outcome(output_size, target=500)

    assert outcome.target_reached is reached
    assert outcome.target_excess_bytes == excess


def test_empty_original_does_not_divide_by_zero():
    outcome = replace(_outcome(0), original_size_bytes=0)

    assert outcome.savings_percent == 0.0
