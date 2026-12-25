"""Sayfa, ekran ve piksel koordinatları arasındaki dönüşümler.

Matrisler PDF'teki gibi satır vektörüyle çarpılır: [x y 1] · M. Ekran
uzayı, sayfanın görünen alanının dik durduğu, sol alttan başlayan punto
koordinatlarıdır."""

import math
from dataclasses import dataclass

import numpy as np
import pikepdf

_QUARTER_TURNS = 4


@dataclass(frozen=True)
class Rect:
    left: float
    bottom: float
    right: float
    top: float

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.top - self.bottom

    @property
    def area(self) -> float:
        return max(0.0, self.width) * max(0.0, self.height)

    def intersect(self, other: "Rect") -> "Rect":
        return Rect(
            max(self.left, other.left),
            max(self.bottom, other.bottom),
            min(self.right, other.right),
            min(self.top, other.top),
        )

    def transform(self, matrix: np.ndarray) -> "Rect":
        """Dönüşen dikdörtgeni çevreleyen eksene paralel dikdörtgen."""
        corners = transform_points(
            matrix,
            [
                (self.left, self.bottom),
                (self.right, self.bottom),
                (self.right, self.top),
                (self.left, self.top),
            ],
        )

        return bounds(corners)


UNIT_SQUARE = Rect(0, 0, 1, 1)
EVERYWHERE = Rect(-math.inf, -math.inf, math.inf, math.inf)


def bounds(points: np.ndarray) -> Rect:
    left, bottom = points.min(axis=0)
    right, top = points.max(axis=0)

    return Rect(float(left), float(bottom), float(right), float(top))


# `matrix` için birim dönüşüm.
IDENTITY_OPERANDS = (1, 0, 0, 1, 0, 0)


def matrix(values) -> np.ndarray:
    a, b, c, d, e, f = (float(value) for value in values)

    return np.array(((a, b, 0), (c, d, 0), (e, f, 1)), dtype=float)


def translation(x: float, y: float) -> np.ndarray:
    return matrix((1, 0, 0, 1, x, y))


def scaling(x: float, y: float) -> np.ndarray:
    return matrix((x, 0, 0, y, 0, 0))


def rotation(
    degrees: float,
    scale: float,
    center: tuple[float, float],
) -> np.ndarray:
    """`center` çevresinde saat yönünün tersine döndürme."""
    angle = math.radians(degrees)
    cos, sin = scale * math.cos(angle), scale * math.sin(angle)

    return (
        translation(-center[0], -center[1])
        @ matrix((cos, sin, -sin, cos, 0, 0))
        @ translation(*center)
    )


def operands(value: np.ndarray) -> list[float]:
    return [
        round(float(item), 6)
        for item in (*value[0, :2], *value[1, :2], *value[2, :2])
    ]


def transform_points(value: np.ndarray, points) -> np.ndarray:
    points = np.asarray(points, dtype=float).reshape(-1, 2)

    return points @ value[:2, :2] + value[2, :2]


@dataclass(frozen=True)
class PageFrame:
    """Sayfanın görünen alanı: CropBox ∩ MediaBox, Rotate uygulanmış."""

    # Kullanıcı uzayında.
    visible: Rect
    # Ekran uzayındaki boyut.
    width: float
    height: float
    user_unit: float
    to_display: np.ndarray

    @classmethod
    def of(cls, page: pikepdf.Page) -> "PageFrame":
        visible = _rect(page.mediabox).intersect(_rect(page.cropbox))

        if visible.width <= 0 or visible.height <= 0:
            raise ValueError("Sayfa boyutu geçersiz.")

        turns = (page.rotation // 90) % _QUARTER_TURNS
        to_display = translation(-visible.left, -visible.bottom)
        width, height = visible.width, visible.height

        for _ in range(turns):
            # Saat yönünde çeyrek dönüş.
            to_display = to_display @ matrix((0, -1, 1, 0, 0, width))
            width, height = height, width

        return cls(
            visible,
            width,
            height,
            _user_unit(page),
            to_display,
        )

    @property
    def rect(self) -> Rect:
        return Rect(0, 0, self.width, self.height)

    @property
    def to_user(self) -> np.ndarray:
        return np.linalg.inv(self.to_display)


def _user_unit(page: pikepdf.Page) -> float:
    """Geçersiz değer, görüntüleyicilerdeki gibi 1 sayılır."""
    try:
        unit = float(page.obj.get("/UserUnit", 1))
    except (TypeError, ValueError):
        return 1.0

    return unit if math.isfinite(unit) and unit > 0 else 1.0


def _rect(box) -> Rect:
    left, bottom, right, top = (float(value) for value in box)

    return Rect(
        min(left, right),
        min(bottom, top),
        max(left, right),
        max(bottom, top),
    )
