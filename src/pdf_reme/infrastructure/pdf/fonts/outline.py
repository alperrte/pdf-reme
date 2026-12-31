"""TrueType harfinin çizim adımları."""

from functools import cache

import uharfbuzz as hb

_STEPS = ("move_to", "line_to", "quadratic_to", "cubic_to", "close_path")


def outline(font: hb.Font, glyph: int) -> tuple[tuple[object, ...], ...]:
    steps: list[tuple[object, ...]] = []
    font.draw_glyph(glyph, _recorder(), steps)

    return tuple(steps)


@cache
def _recorder() -> hb.DrawFuncs:
    functions = hb.DrawFuncs()

    for kind in _STEPS:
        getattr(functions, f"set_{kind}_func")(
            lambda *step, kind=kind: step[-1].append((kind, *step[:-1]))
        )

    return functions
