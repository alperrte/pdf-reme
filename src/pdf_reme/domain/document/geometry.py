"""Düzlem geometrisinin değişmez değer türleri.

- Birim PDF kullanıcı uzayı birimidir; x sağa, y yukarı artar. Görüntü
  koordinatı yalnızca `PageGeometry.to_image` sonucunda vardır.
- Matrisler PDF'teki gibi satır vektörüyle çarpılır: [x y 1] · M.
  `A @ B` önce A'yı, sonra B'yi uygular.
- Açılar derecedir, saat yönünün tersi artıdır.
- Değerler yuvarlanmaz, eşitlik kesindir. Hoşgörü yalnızca onu isteyen
  işlemde (`Box.contains`) uygulanır.
"""

import math
from dataclasses import astuple, dataclass

from pdf_reme.domain.document.values import (
    DocumentValueError,
    finite_number,
    require_type,
)

# Kapsama denetiminde kayan nokta hatası için pay: puntonun milyonda biri.
COORDINATE_TOLERANCE = 1e-6
# Determinantın, çarpanlarının büyüklüğüne oranı. Mutlak eşik, çok küçük
# ama geçerli ölçekleri tekil sayardı.
_SINGULAR_RATIO = 1e-12


@dataclass(frozen=True, slots=True)
class Point:
    x: float
    y: float

    def __post_init__(self) -> None:
        # Bir sayfada milyonlarca nokta kurulur.
        if (
            type(self.x) is float
            and type(self.y) is float
            and math.isfinite(self.x + self.y)
        ):
            return

        object.__setattr__(self, "x", finite_number(self.x))
        object.__setattr__(self, "y", finite_number(self.y))


@dataclass(frozen=True, slots=True)
class Matrix:
    """x' = a·x + c·y + e, y' = b·x + d·y + f."""

    a: float
    b: float
    c: float
    d: float
    e: float
    f: float

    def __post_init__(self) -> None:
        # Her yazma komutu en az iki matris kurar.
        if (
            type(self.a) is float
            and type(self.b) is float
            and type(self.c) is float
            and type(self.d) is float
            and type(self.e) is float
            and type(self.f) is float
            and math.isfinite(
                self.a + self.b + self.c + self.d + self.e + self.f
            )
        ):
            return

        for name in ("a", "b", "c", "d", "e", "f"):
            object.__setattr__(self, name, finite_number(getattr(self, name)))

    @classmethod
    def identity(cls) -> "Matrix":
        return cls(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

    @classmethod
    def translation(cls, x: float, y: float) -> "Matrix":
        return cls(1.0, 0.0, 0.0, 1.0, x, y)

    @classmethod
    def scaling(cls, x: float, y: float) -> "Matrix":
        return cls(x, 0, 0, y, 0, 0)

    @classmethod
    def rotation(cls, degrees: float) -> "Matrix":
        """Başlangıç noktası çevresinde, saat yönünün tersine."""
        angle = math.radians(finite_number(degrees))
        cos, sin = math.cos(angle), math.sin(angle)

        return cls(cos, sin, -sin, cos, 0, 0)

    def moved(self, x: float, y: float) -> "Matrix":
        """`Matrix.translation(x, y) @ self`, tek matris kurarak."""
        return Matrix(
            self.a,
            self.b,
            self.c,
            self.d,
            x * self.a + y * self.c + self.e,
            x * self.b + y * self.d + self.f,
        )

    def __matmul__(self, other: "Matrix") -> "Matrix":
        return Matrix(
            self.a * other.a + self.b * other.c,
            self.a * other.b + self.b * other.d,
            self.c * other.a + self.d * other.c,
            self.c * other.b + self.d * other.d,
            self.e * other.a + self.f * other.c + other.e,
            self.e * other.b + self.f * other.d + other.f,
        )

    def apply(self, point: Point) -> Point:
        return Point(
            self.a * point.x + self.c * point.y + self.e,
            self.b * point.x + self.d * point.y + self.f,
        )

    def inverse(self) -> "Matrix":
        """Alanı yok eden matrisin tersi yoktur: DocumentValueError."""
        first, second = self.a * self.d, self.b * self.c
        determinant = first - second

        if abs(determinant) <= _SINGULAR_RATIO * (abs(first) + abs(second)):
            raise DocumentValueError(f"Tekil matris: {astuple(self)}")

        return Matrix(
            self.d / determinant,
            -self.b / determinant,
            -self.c / determinant,
            self.a / determinant,
            (self.c * self.f - self.d * self.e) / determinant,
            (self.b * self.e - self.a * self.f) / determinant,
        )


@dataclass(frozen=True, slots=True)
class Box:
    """Eksenlere paralel dikdörtgen. Genişliği veya yüksekliği sıfır
    olabilir, eksi olamaz."""

    left: float
    bottom: float
    right: float
    top: float

    def __post_init__(self) -> None:
        for name in ("left", "bottom", "right", "top"):
            object.__setattr__(self, name, finite_number(getattr(self, name)))

        if self.left > self.right or self.bottom > self.top:
            raise DocumentValueError(f"Ters kutu: {astuple(self)}")

        # Sonlu iki kenarın farkı taşabilir.
        finite_number(self.width)
        finite_number(self.height)

    @classmethod
    def from_corners(cls, first: Point, second: Point) -> "Box":
        """PDF bir dikdörtgeni herhangi iki karşıt köşesiyle verebilir."""
        return cls(
            min(first.x, second.x),
            min(first.y, second.y),
            max(first.x, second.x),
            max(first.y, second.y),
        )

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.top - self.bottom

    def intersection(self, other: "Box") -> "Box | None":
        """Ortak yer yoksa None. Yalnızca kenarı değen kutuların kesişimi,
        alanı sıfır olan bir kutudur."""
        left, right = max(self.left, other.left), min(self.right, other.right)
        bottom, top = max(self.bottom, other.bottom), min(self.top, other.top)

        if left > right or bottom > top:
            return None

        return Box(left, bottom, right, top)

    def union(self, other: "Box") -> "Box":
        """İkisini de içine alan en küçük kutu."""
        return Box(
            min(self.left, other.left),
            min(self.bottom, other.bottom),
            max(self.right, other.right),
            max(self.top, other.top),
        )

    def contains(self, other: "Box | Point") -> bool:
        """Kenar içeridedir; `COORDINATE_TOLERANCE` kadar taşma sayılmaz."""
        if isinstance(other, Point):
            other = Box(other.x, other.y, other.x, other.y)

        return (
            other.left >= self.left - COORDINATE_TOLERANCE
            and other.bottom >= self.bottom - COORDINATE_TOLERANCE
            and other.right <= self.right + COORDINATE_TOLERANCE
            and other.top <= self.top + COORDINATE_TOLERANCE
        )

    def transformed(self, matrix: Matrix) -> "Quad":
        """Döndürme ve eğme kutuyu dörtgene çevirir; çevreleyen kutu
        gerekiyorsa sonucun `bounds` değeri istenir."""
        return Quad(
            matrix.apply(Point(self.left, self.bottom)),
            matrix.apply(Point(self.right, self.bottom)),
            matrix.apply(Point(self.right, self.top)),
            matrix.apply(Point(self.left, self.top)),
        )


@dataclass(frozen=True, slots=True)
class Quad:
    """Dönük veya eğik bir dikdörtgenin dört köşesi. Köşe adları sayfaya
    değil içeriğin kendi yönüne göredir: baş aşağı yazının `bottom_left`
    köşesi sayfada sağ üstte durur."""

    bottom_left: Point
    bottom_right: Point
    top_right: Point
    top_left: Point

    def __post_init__(self) -> None:
        if (
            type(self.bottom_left) is Point
            and type(self.bottom_right) is Point
            and type(self.top_right) is Point
            and type(self.top_left) is Point
        ):
            return

        for corner in self.corners:
            require_type(corner, Point)

    @property
    def corners(self) -> tuple[Point, Point, Point, Point]:
        return (
            self.bottom_left,
            self.bottom_right,
            self.top_right,
            self.top_left,
        )

    @property
    def bounds(self) -> Box:
        xs = [corner.x for corner in self.corners]
        ys = [corner.y for corner in self.corners]

        return Box(min(xs), min(ys), max(xs), max(ys))

    def transformed(self, matrix: Matrix) -> "Quad":
        return Quad(*(matrix.apply(corner) for corner in self.corners))
