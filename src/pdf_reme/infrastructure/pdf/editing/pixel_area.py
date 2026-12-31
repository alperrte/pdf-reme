"""Sayfa görüntüsündeki dikdörtgen alanlar."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, slots=True)
class PixelArea:
    """Sayfanın dışına da taşabilir. Dörtgenler piksel koordinatındadır:
    harfin yönüne göre sol alt, sağ alt, sağ üst, sol üst."""

    left: int
    top: int
    right: int
    bottom: int

    @classmethod
    def around(cls, quads: np.ndarray, margin: int = 0) -> "PixelArea":
        low = np.floor(quads.min(axis=(0, 1))).astype(int) - margin
        high = np.ceil(quads.max(axis=(0, 1))).astype(int) + margin

        return cls(int(low[0]), int(low[1]), int(high[0]), int(high[1]))

    @property
    def shape(self) -> tuple[int, int]:
        return self.bottom - self.top, self.right - self.left

    def touches(self, quads: np.ndarray) -> np.ndarray:
        low, high = quads.min(axis=1), quads.max(axis=1)

        return (
            (low < (self.right, self.bottom)) & (high > (self.left, self.top))
        ).all(axis=1)

    def shifted(self, right: int, down: int) -> "PixelArea":
        return PixelArea(
            self.left + right,
            self.top + down,
            self.right + right,
            self.bottom + down,
        )

    def slices(self, part: "PixelArea") -> tuple[slice, slice]:
        """`part` alanının bu alandan kesilmiş görüntüdeki yeri."""
        return (
            slice(part.top - self.top, part.bottom - self.top),
            slice(part.left - self.left, part.right - self.left),
        )

    def crop(self, image: np.ndarray) -> np.ndarray:
        """Sayfanın dışında kalan pikseller sıfırdır."""
        height, width = image.shape[:2]
        result = np.zeros((*self.shape, *image.shape[2:]), image.dtype)
        top, bottom = max(0, self.top), min(height, self.bottom)
        left, right = max(0, self.left), min(width, self.right)

        if top < bottom and left < right:
            result[
                top - self.top : bottom - self.top,
                left - self.left : right - self.left,
            ] = image[top:bottom, left:right]

        return result

    def inside(self, quad: np.ndarray) -> np.ndarray:
        """Merkezi `quad` içinde kalan pikseller."""
        sides = np.column_stack((quad[1] - quad[0], quad[3] - quad[0]))

        if not np.linalg.det(sides):
            return np.zeros(self.shape, bool)

        rows, columns = np.indices(self.shape)
        points = np.stack(
            (columns + self.left + 0.5, rows + self.top + 0.5)
        ).reshape(2, -1)
        across = np.linalg.solve(sides, points - quad[0][:, None])

        return (
            ((across >= 0) & (across <= 1)).all(axis=0).reshape(self.shape)
        )
