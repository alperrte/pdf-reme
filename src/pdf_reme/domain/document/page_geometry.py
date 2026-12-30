"""Sayfanın kullanıcı uzayı ile ekrandaki görünümü arasındaki dönüşüm."""

from dataclasses import dataclass

from pdf_reme.domain.document.geometry import Box, Matrix
from pdf_reme.domain.document.values import (
    DocumentValueError,
    finite_number,
    require_index,
    require_type,
)

_QUARTER_TURN = 90
_FULL_TURN = 360


@dataclass(frozen=True, slots=True)
class PageGeometry:
    """Üç uzay vardır:

    - **Kullanıcı uzayı:** içerik akışının koordinatları; y yukarı.
    - **Ekran uzayı:** görünen alanın dik durduğu, sol alttan başlayan
      kullanıcı birimleri; y yukarı. V1'in `PageFrame` sınıfıyla aynıdır.
    - **Görüntü uzayı:** sol üstten başlayan pikseller; y aşağı. Tam sayılar
      piksel kenarlarıdır, ilk pikselin ortası 0,5'tir.
    """

    media_box: Box
    # Sayfada yoksa MediaBox ile aynıdır.
    crop_box: Box
    # Saat yönünde derece: 0, 90, 180 veya 270.
    rotation: int = 0
    # Bir kullanıcı biriminin 1/72 inç cinsinden boyu. İçeriğin
    # koordinatlarını değil, yalnızca sayfanın gerçek boyutunu değiştirir.
    user_unit: float = 1.0

    def __post_init__(self) -> None:
        require_type(self.media_box, Box)
        require_type(self.crop_box, Box)
        object.__setattr__(self, "user_unit", finite_number(self.user_unit))

        if self.user_unit <= 0:
            raise DocumentValueError(f"Geçersiz UserUnit: {self.user_unit}")

        require_index(self.rotation)

        if self.rotation not in range(0, _FULL_TURN, _QUARTER_TURN):
            raise DocumentValueError("Dönüş 0, 90, 180 veya 270 olmalıdır.")

        visible = self.media_box.intersection(self.crop_box)

        if visible is None or not visible.width or not visible.height:
            raise DocumentValueError("Sayfanın görünen alanı yok.")

        for size in self.physical_size:
            finite_number(size)

    @property
    def visible_box(self) -> Box:
        """CropBox ∩ MediaBox, kullanıcı uzayında."""
        return self.media_box.intersection(self.crop_box)

    @property
    def display_size(self) -> tuple[float, float]:
        """Dönüş uygulanmış genişlik ve yükseklik, kullanıcı birimiyle."""
        visible = self.visible_box

        if self.rotation % (2 * _QUARTER_TURN):
            return visible.height, visible.width

        return visible.width, visible.height

    @property
    def physical_size(self) -> tuple[float, float]:
        """Dönüş uygulanmış gerçek boyut, 1/72 inç ile."""
        width, height = self.display_size

        return width * self.user_unit, height * self.user_unit

    @property
    def to_display(self) -> Matrix:
        """Kullanıcı uzayından ekran uzayına."""
        visible = self.visible_box
        matrix = Matrix.translation(-visible.left, -visible.bottom)
        width, height = visible.width, visible.height

        for _ in range(self.rotation // _QUARTER_TURN):
            # Saat yönünde çeyrek dönüş; tam sayılı olduğu için hatasızdır.
            matrix = matrix @ Matrix(0, -1, 1, 0, 0, width)
            width, height = height, width

        return matrix

    def to_image(self, width: int, height: int) -> Matrix:
        """Kullanıcı uzayından, görünen alanın tamamının `width` × `height`
        piksele çizildiği görüntüye. Tersi `inverse()` ile alınır."""
        if width <= 0 or height <= 0:
            raise DocumentValueError(f"Geçersiz görüntü: {width}x{height}")

        display_width, display_height = self.display_size

        return (
            self.to_display
            @ Matrix.scaling(width / display_width, -height / display_height)
            @ Matrix.translation(0, height)
        )
