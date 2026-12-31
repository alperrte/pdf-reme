"""Nesne ağı karşılaştırmasında sayıların değeri, diğerlerinin türü geçerlidir."""

from decimal import Decimal

import pytest
from pikepdf import Array

from pdf_reme.infrastructure.pdf.editing.document_comparison import (
    GraphComparison,
)


@pytest.mark.parametrize(
    ("old", "new", "is_same"),
    [
        (Decimal(-12), -12, True),
        (Decimal("-12.0"), -12, True),
        (Decimal("-12.5"), -12, False),
        (Decimal("0.1"), Decimal("0.10"), True),
        (3, 4, False),
        (True, 1, False),
        (False, Decimal(0), False),
        (None, 0, False),
        (True, True, True),
    ],
)
def test_numbers_are_compared_by_value(old, new, is_same):
    comparison = GraphComparison(lambda: None)

    assert comparison.same(Array([old, "a"]), Array([new, "a"])) is is_same
