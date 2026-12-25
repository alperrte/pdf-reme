"""Tarama ölçümleri: silinecek kenar, resim ve kâğıt ayrımı."""

import cv2
import numpy as np
import pytest

from pdf_reme.application.enhancement.analysis import recommended_adjustments
from pdf_reme.infrastructure.pdf.enhancement.scan_analyzer import measure_scan

DPI = (150.0, 150.0)
HEIGHT, WIDTH = 1650, 1275
BAND = 150
WORN_PAPER = (226, 205, 165)
PRINTED_YELLOW = (253, 250, 204)


def page(color=(250, 250, 250), noise=0.0):
    pixels = np.full((HEIGHT, WIDTH, 3), color, np.uint8)

    for row in range(200, 1200, 40):
        cv2.putText(
            pixels,
            "Lorem ipsum dolor sit amet consectetur",
            (150, row),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.9,
            (40, 40, 40),
            2,
        )

    return with_noise(pixels, noise)


def with_noise(pixels, amount):
    random = np.random.default_rng(1)
    noisy = pixels + random.normal(0, amount, pixels.shape)

    return np.clip(noisy, 0, 255).astype(np.uint8)


def write_light(pixels, text, origin, color, scale=0.8, thickness=2):
    cv2.putText(
        pixels, text, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thickness
    )


def with_dark_bottom(label=None):
    pixels = page()
    pixels[-BAND:] = 8

    if label is not None:
        # Etiket, bandın kendisi gibi neredeyse siyahtır.
        write_light(pixels, label, (600, HEIGHT - 60), (52, 52, 52))

    return with_noise(pixels, 1.5)


def measure(pixels):
    return measure_scan(pixels, DPI, False)


def share(mask, top, bottom, left=0, right=WIDTH):
    """Bölgenin haritada işaretli kısmı."""
    full = cv2.resize(mask, (WIDTH, HEIGHT))

    return float((full[top:bottom, left:right] > 0.5).mean())


def test_empty_dark_band_is_a_scanner_edge():
    measured = measure(with_dark_bottom())

    assert share(measured.edges, HEIGHT - BAND, HEIGHT) > 0.95


def test_faint_label_in_a_dark_band_is_kept():
    measured = measure(with_dark_bottom("Letter from General Foch to"))

    assert not measured.edges.any()


def bilevel_with_dark_left():
    pixels = np.where(page() > 127, 255, 0).astype(np.uint8)
    pixels[:, :60] = 0

    return pixels


def test_specks_in_a_black_white_border_are_not_writing():
    pixels = bilevel_with_dark_left()
    # Kıvrık köşede tek tük beyaz benek kalır.
    for row, column in np.random.default_rng(1).integers(4, 56, (60, 2)):
        pixels[row * 2 : row * 2 + 2, column : column + 2] = 255

    measured = measure_scan(pixels, DPI, True)

    assert share(measured.edges, 150, HEIGHT, 0, 50) > 0.95


def test_white_label_in_a_black_white_band_is_kept():
    pixels = np.where(page() > 127, 255, 0).astype(np.uint8)
    pixels[-BAND:] = 0
    write_light(pixels, "Letter from General", (500, HEIGHT - 60), (255,) * 3)

    assert not measure_scan(pixels, DPI, True).edges.any()


def test_light_leaking_beside_the_lid_is_not_writing():
    pixels = page()
    pixels[:, -60:] = 8
    # Kapak ile cam arasındaki açık şerit bütün kenar boyunca uzanır.
    pixels[:, -10:-4] = 90
    measured = measure(pixels)

    assert share(measured.edges, 0, HEIGHT, WIDTH - 50, WIDTH - 12) > 0.95


@pytest.mark.parametrize("band", [(170, 225, 250), (30, 90, 140)])
def test_black_logo_in_a_colored_header_is_kept(band):
    pixels = page()
    pixels[:120] = band
    pixels[:70, 60:110] = 5
    pixels[:70, 130:180] = 5

    assert not measure(pixels).edges.any()


def test_dark_corner_of_a_photo_is_kept():
    pixels = page()
    photo = np.linspace(40, 190, 500)[:, None]
    pixels[:400, -500:] = photo[None]
    pixels[:150, -140:] = 6

    assert not measure(pixels).edges.any()


def test_banner_with_white_letters_is_one_picture():
    pixels = page(PRINTED_YELLOW)
    pixels[:150] = (15, 85, 135)
    # Sık ve kalın harfler, bandı kâğıda benzetir.
    write_light(pixels, "USGS", (20, 110), (255, 255, 255), 3.4, 14)
    write_light(pixels, "science for a changing", (20, 140), (255,) * 3, 0.7)
    measured = measure(pixels)

    assert share(measured.picture, 5, 140) > 0.95


def test_printed_background_keeps_its_color():
    summary = measure(page(PRINTED_YELLOW)).summary

    assert summary.has_printed_background
    assert recommended_adjustments(summary).background == 0


@pytest.mark.parametrize("color", [WORN_PAPER, (178, 150, 115)])
def test_yellowed_paper_is_still_cleaned(color):
    summary = measure(page(color, noise=3.0)).summary

    assert not summary.has_printed_background
    assert recommended_adjustments(summary).background > 60


def test_soft_shadow_inside_worn_paper_is_not_a_picture():
    pixels = page(WORN_PAPER).astype(np.float32)
    shade = np.zeros((HEIGHT, WIDTH), np.float32)
    cv2.ellipse(shade, (600, 1350), (330, 170), 0, 0, 360, 1.0, -1)
    shade = cv2.GaussianBlur(shade, (0, 0), 45)
    pixels *= (1 - 0.4 * shade)[..., None]
    measured = measure(with_noise(pixels, 3.0))

    assert measured.summary.picture_ratio < 0.01


def test_gray_box_of_a_printed_page_stays_a_picture():
    pixels = page()
    pixels[1250:1550, 200:1000] = 190
    measured = measure(pixels)

    assert share(measured.picture, 1260, 1540, 210, 990) > 0.95
