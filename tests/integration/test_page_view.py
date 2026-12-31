"""Yuvarlanmış harf ile gerçek değişikliği ayıran piksel ölçüsü."""

import numpy as np
import pytest

from pdf_reme.infrastructure.pdf.editing.page_view import moved_ink

PAPER = 255


def picture(*columns):
    """Ortasında, sütunları verilen tonlarda dikey bir çizgi olan sayfa."""
    image = np.full((12, 12, 3), PAPER, np.uint8)
    image[3:9, 5 : 5 + len(columns)] = np.array(columns)[None, :, None]

    return image


def is_changed(first, second):
    return bool((moved_ink(first, second) | moved_ink(second, first)).any())


@pytest.mark.parametrize(
    "rounded",
    [
        picture(PAPER, 0, PAPER),
        # Bir piksel yana.
        picture(PAPER, PAPER, 0),
        # Pikselin beşte biri kadar yana.
        picture(PAPER, 51, 204),
    ],
)
def test_rounded_place_of_a_line_is_not_a_change(rounded):
    assert not is_changed(picture(PAPER, 0, PAPER), rounded)


@pytest.mark.parametrize(
    "changed",
    [
        picture(),
        picture(PAPER, PAPER, PAPER, 0),
        picture(PAPER, 0, PAPER, 0),
        picture(PAPER, 0, 0, 0),
    ],
    ids=["lost", "moved", "doubled", "bold"],
)
def test_real_change_is_seen(changed):
    assert is_changed(picture(PAPER, 0, PAPER), changed)


def test_faint_ink_is_not_overlooked():
    assert is_changed(picture(), picture(PAPER - 10))
