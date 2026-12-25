"""Renk geçişlerinin ve taban renklerinin griye çeviren PDF işlevleri."""

import itertools

import numpy as np
import pikepdf
from pikepdf import Array, Dictionary, Name, Stream

from pdf_reme.application.color_mode import ColorMode
from pdf_reme.infrastructure.pdf.color.color_spaces import (
    UnsafeColorError,
    component_count,
    family,
    is_gray,
)
from pdf_reme.infrastructure.pdf.color.content_colors import (
    black_or_white,
)
from pdf_reme.infrastructure.pdf.color.gray_probe import GrayProbe

_AXIAL = 2
_RADIAL = 3
# Bileşen sayısına göre her eksendeki örnek sayısı.
_GRID_SIZES = {1: 256, 3: 17, 4: 9}
# Bileşenleri 0-1 arasında olmayan uzaylar.
_OTHER_RANGES = frozenset({"/Lab", "/Indexed", "/I"})


def gray_shading(
    pdf: pikepdf.Pdf,
    shading,
    probe: GrayProbe,
    mode: ColorMode,
) -> dict[str, object]:
    """Geçişin değişecek girdileri; zaten griyse boş."""
    space = shading.ColorSpace
    is_ink = mode == ColorMode.BLACK_WHITE

    if is_gray(space) and not is_ink:
        return {}

    entries: dict[str, object] = {}

    if "/Background" in shading:
        color = tuple(float(value) for value in shading.Background)
        gray = probe.grays(pdf, space, [color])[color]
        value = black_or_white(gray, is_area=True) if is_ink else gray
        entries["/Background"] = Array([round(value, 3)])

    if "/Function" in shading and shading.ShadingType != 1:
        domain = _function_domain(shading)
        samples = probe.strip(pdf, space, shading.Function, domain)
        entries["/ColorSpace"] = Name.DeviceGray
        entries["/Function"] = _sampled(
            pdf, _toned(samples, is_ink), [domain], [len(samples)]
        )
    else:
        # Köşe renkleri veya iki değişkenli işlev aynen kalır; griye
        # çevirmeyi renk uzayı yapar.
        entries["/ColorSpace"] = _gray_space(pdf, space, probe, is_ink)

    return entries


def _function_domain(shading) -> tuple[float, float]:
    if shading.ShadingType in (_AXIAL, _RADIAL):
        low, high = shading.get("/Domain", [0, 1])
    else:
        # Köşe verisindeki değişkenin aralığı.
        low, high = list(shading.Decode)[4:6]

    if not float(high) > float(low):
        raise UnsafeColorError("Renk geçişinin aralığı geçersiz.")

    return float(low), float(high)


def _gray_space(
    pdf: pikepdf.Pdf,
    space,
    probe: GrayProbe,
    is_ink: bool,
) -> Array:
    count = component_count(space)

    if count not in _GRID_SIZES or family(space) in _OTHER_RANGES:
        raise UnsafeColorError("Renk geçişinin uzayı desteklenmiyor.")

    size = _GRID_SIZES[count]
    levels = [index / (size - 1) for index in range(size)]
    # Örneklerde en hızlı ilk bileşen değişir.
    colors = [
        tuple(reversed(values))
        for values in itertools.product(levels, repeat=count)
    ]
    grays = probe.grays(pdf, space, colors)
    function = _sampled(
        pdf,
        _toned(np.array([grays[color] for color in colors]), is_ink),
        [(0, 1)] * count,
        [size] * count,
    )
    names = Array([Name(f"/C{index}") for index in range(count)])

    return Array([Name.DeviceN, names, Name.DeviceGray, function])


def _toned(samples: np.ndarray, is_ink: bool) -> np.ndarray:
    if not is_ink:
        return samples

    return np.array([black_or_white(value, is_area=True) for value in samples])


def _sampled(
    pdf: pikepdf.Pdf,
    samples: np.ndarray,
    domains: list[tuple[float, float]],
    sizes: list[int],
) -> Stream:
    data = np.rint(np.clip(samples, 0, 1) * 255).astype(np.uint8)
    settings = Dictionary(
        FunctionType=0,
        Domain=Array([value for domain in domains for value in domain]),
        Range=Array([0, 1]),
        Size=Array(sizes),
        BitsPerSample=8,
    )

    return pdf.make_stream(data.tobytes(), settings)
