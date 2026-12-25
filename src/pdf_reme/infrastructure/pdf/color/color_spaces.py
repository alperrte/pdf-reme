"""Renk uzaylarının dönüşüm için gereken özellikleri."""

import pikepdf
from pikepdf import Array, Name, Stream

GRAY_SPACES = (Name.DeviceGray, Name.G)
RGB_SPACES = (Name.DeviceRGB, Name.RGB)
CMYK_SPACES = (Name.DeviceCMYK, Name.CMYK)
_FIXED_COUNTS = {"/CalGray": 1, "/CalRGB": 3, "/Lab": 3}
_ONE_COMPONENT = frozenset({"/Separation", "/Indexed", "/I"})
_CMYK_COMPONENTS = 4
_MAX_NESTING = 8


class UnsafeColorError(Exception):
    """Bu renk veya çizim, tonu bilinerek dönüştürülemez."""


def family(space) -> str:
    """Uzayın adı: `/DeviceRGB`, `/ICCBased`, `/Pattern`..."""
    if isinstance(space, Array) and len(space):
        return str(space[0])

    return str(space) if isinstance(space, Name) else ""


def component_count(space) -> int:
    if space in GRAY_SPACES:
        return 1

    if space in RGB_SPACES:
        return 3

    if space in CMYK_SPACES:
        return _CMYK_COMPONENTS

    name = family(space)

    if name in _FIXED_COUNTS:
        return _FIXED_COUNTS[name]

    if name in _ONE_COMPONENT:
        return 1

    if name == "/DeviceN":
        return len(space[1])

    if name == "/ICCBased" and isinstance(space[1], Stream):
        return int(space[1].N)

    raise UnsafeColorError(f"Tanınmayan renk uzayı: {name}")


def is_gray(space) -> bool:
    """Uzayda gri dışında renk tanımlanamaz."""
    if space in GRAY_SPACES or family(space) == "/CalGray":
        return True

    if family(space) in ("/Indexed", "/I"):
        return is_gray(space[1])

    return family(space) == "/ICCBased" and component_count(space) == 1


def is_ink_based(space, depth: int = 0) -> bool:
    """Siyahı, ekranda tam siyah görünmeyen baskı mürekkebi olan uzay."""
    if depth > _MAX_NESTING:
        raise UnsafeColorError("Renk uzayı iç içe geçmiş.")

    if space in CMYK_SPACES:
        return True

    name = family(space)

    if name == "/ICCBased":
        return component_count(space) == _CMYK_COMPONENTS

    if name in ("/Indexed", "/I"):
        return is_ink_based(space[1], depth + 1)

    return name in ("/Separation", "/DeviceN") and is_ink_based(
        space[2], depth + 1
    )


def initial_color(space) -> tuple[float, ...]:
    """`cs` işlecinin seçtiği renk."""
    count = component_count(space)

    if space in CMYK_SPACES:
        return 0.0, 0.0, 0.0, 1.0

    if family(space) in ("/Separation", "/DeviceN"):
        return (1.0,) * count

    return (0.0,) * count


def cache_key(space: pikepdf.Object) -> object:
    if space.is_indirect:
        return space.objgen

    return space.unparse()
