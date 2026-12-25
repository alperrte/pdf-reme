"""Dolu bir yolun çizgi ve simge mi, zemin mi olduğunun ayrımı."""

from collections.abc import Iterator

Point = tuple[float, float]

# İnce kenarı bundan kısa olan şekil çizgidir (nokta veya kenar oranı).
_MAX_LINE_WIDTH = 1.5
_MAX_LINE_RATIO = 0.05
# Simgenin en uzun kenarı (nokta) ve çevreleyen dikdörtgendeki en büyük
# payı; daire bu payın içinde, köşesi yuvarlatılmış zemin dışındadır.
_MAX_SYMBOL_SIDE = 40.0
_MAX_SYMBOL_FILL = 0.8

_POINT_COUNTS = {b"m": 1, b"l": 1, b"c": 3, b"v": 2, b"y": 2}


def is_line_or_symbol(path: bytes, scale: float) -> bool:
    """`path`: yolun işleçleri. `scale`: bir birimin nokta karşılığı."""
    try:
        parts = list(_subpaths(path))
    except (ValueError, IndexError):
        return False

    if not parts:
        return False

    if all(_is_line(part, scale) for part in parts):
        return True

    width, height = _sides([point for part in parts for point in part])
    area = abs(sum(_signed_area(part) for part in parts))

    return (
        max(width, height) * scale <= _MAX_SYMBOL_SIDE
        and area <= _MAX_SYMBOL_FILL * width * height
    )


def _subpaths(path: bytes) -> Iterator[list[Point]]:
    """Eğriler, denetim noktalarından geçen çokgen olarak alınır."""
    points: list[Point] = []
    numbers: list[float] = []

    for token in path.split():
        if token == b"re":
            x, y, width, height = numbers[-4:]
            yield [
                (x, y),
                (x + width, y),
                (x + width, y + height),
                (x, y + height),
            ]
        elif token in _POINT_COUNTS:
            if token == b"m":
                if len(points) > 1:
                    yield points

                points = []

            values = numbers[-2 * _POINT_COUNTS[token] :]
            points += zip(values[::2], values[1::2], strict=True)
        elif token not in (b"h", b"W", b"W*"):
            numbers.append(float(token))
            continue

        numbers.clear()

    if len(points) > 1:
        yield points


def _is_line(points: list[Point], scale: float) -> bool:
    short, long = sorted(_sides(points))

    return short * scale <= _MAX_LINE_WIDTH or short <= _MAX_LINE_RATIO * long


def _sides(points: list[Point]) -> Point:
    columns, rows = zip(*points, strict=True)

    return max(columns) - min(columns), max(rows) - min(rows)


def _signed_area(points: list[Point]) -> float:
    return (
        sum(
            x * next_y - next_x * y
            for (x, y), (next_x, next_y) in zip(
                points, points[1:] + points[:1], strict=True
            )
        )
        / 2
    )
