"""`q` ile saklanan ve `Q` ile geri dönen durum (ISO 32000-1, 8.4 ve 9.3).

Okunamayan bir değer None olur; yerine varsayılan veya önceki değer
konmaz. Metin matrisi bu durumun parçası değildir: `q` ve `Q` onu
etkilemez."""

from dataclasses import dataclass, field

from pikepdf import Dictionary, Name, Object

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Matrix
from pdf_reme.domain.document.source import ResourceReference
from pdf_reme.domain.document.text import (
    Color,
    ColorSpace,
    TextRenderingMode,
    Unresolved,
)
from pdf_reme.infrastructure.pdf.content.instructions import Operand
from pdf_reme.infrastructure.pdf.fonts.font_reader import Font

_FILL_ALPHA, _STROKE_ALPHA = "/ca", "/CA"
_SOFT_MASK, _BLEND_MODE = "/SMask", "/BM"
_OPAQUE_BLENDING = (Name.Normal, Name.Compatible)
_DEVICE_SPACES = {
    "/DeviceGray": ColorSpace.GRAY,
    "/DeviceRGB": ColorSpace.RGB,
    "/DeviceCMYK": ColorSpace.CMYK,
}
# Sayfa, cihaz renklerini bu adlarla başka bir uzaya yönlendirebilir (8.6.5.6).
_SPACE_OVERRIDES = {
    ColorSpace.GRAY: "/DefaultGray",
    ColorSpace.RGB: "/DefaultRGB",
    ColorSpace.CMYK: "/DefaultCMYK",
}
_INITIAL_COMPONENTS = {
    ColorSpace.GRAY: (0.0,),
    ColorSpace.RGB: (0.0, 0.0, 0.0),
    ColorSpace.CMYK: (0.0, 0.0, 0.0, 1.0),
}


@dataclass(frozen=True, slots=True)
class Paint:
    """Geçerli renk uzayı ve içindeki renk. Uzay çözülemiyorsa renk de aynı
    nedenle çözülemez."""

    space: ColorSpace | Unresolved
    color: Color | Unresolved


UNKNOWN_PAINT = Paint(Unresolved.UNKNOWN, Unresolved.UNKNOWN)
_UNSUPPORTED_PAINT = Paint(Unresolved.UNSUPPORTED, Unresolved.UNSUPPORTED)


@dataclass(frozen=True, slots=True)
class FontSelection:
    reference: ResourceReference | Unresolved
    font: Font | EditabilityReason


@dataclass(slots=True)
class GraphicsState:
    fill: Paint
    stroke: Paint
    ctm: Matrix | None = field(default_factory=Matrix.identity)
    # Font ve boyutun başlangıç değeri yoktur (9.3.1).
    font: FontSelection | None = None
    size: float | None = None
    character_spacing: float | None = 0.0
    word_spacing: float | None = 0.0
    horizontal_scale: float | None = 1.0
    leading: float | None = 0.0
    rise: float | None = 0.0
    rendering_mode: TextRenderingMode | None = TextRenderingMode.FILL
    # Rengi görünenden farklı kılan, geçerli `ExtGState` anahtarları.
    transparency: frozenset[str] = frozenset()
    # Saydam çizilen bir grubun içi; grup kendi saydamlığını sıfırlar ama
    # sonucu yine saydam çizilir (11.6.6).
    is_in_transparent_group: bool = False
    is_clipped: bool = False

    @property
    def fill_color(self) -> Color | Unresolved:
        return self._visible(self.fill, _FILL_ALPHA)

    @property
    def stroke_color(self) -> Color | Unresolved:
        return self._visible(self.stroke, _STROKE_ALPHA)

    def _visible(self, paint: Paint, alpha: str) -> Color | Unresolved:
        """Model saydamlık taşımaz; saydam çizilen renk tek başına yanlış
        bilgi olurdu."""
        if self.is_in_transparent_group or self.transparency & {
            alpha,
            _SOFT_MASK,
            _BLEND_MODE,
        }:
            return Unresolved.UNSUPPORTED

        return paint.color

    @property
    def is_blended(self) -> bool:
        return self.is_in_transparent_group or bool(
            self.transparency - {_STROKE_ALPHA}
        )

    @property
    def has_soft_mask(self) -> bool:
        return _SOFT_MASK in self.transparency

    def apply_transparency(self, parameters: Dictionary) -> None:
        for key, is_opaque in (
            (_FILL_ALPHA, lambda value: value == 1),
            (_STROKE_ALPHA, lambda value: value == 1),
            (_SOFT_MASK, lambda value: value == Name("/None")),
            (_BLEND_MODE, lambda value: value in _OPAQUE_BLENDING),
        ):
            if key in parameters:
                self.transparency -= {key}

                if not is_opaque(parameters.get(key)):
                    self.transparency |= {key}

    def enter_group(self) -> None:
        """Grup, dolgu saydamlığıyla çizilir."""
        self.is_in_transparent_group |= bool(
            self.transparency - {_STROKE_ALPHA}
        )

    def lose_transparency(self) -> None:
        """`gs` okunamadı; saydamlığı değiştirmiş olabilir."""
        self.transparency = frozenset(
            {_FILL_ALPHA, _STROKE_ALPHA, _SOFT_MASK, _BLEND_MODE}
        )


def device_paint(
    space: ColorSpace,
    components: tuple[float, ...],
    color_spaces: Object | None,
) -> Paint:
    if color_spaces is not None and _SPACE_OVERRIDES[space] in color_spaces:
        return _UNSUPPORTED_PAINT

    # Aralık dışı bileşen en yakın geçerli değere çekilir (8.6.4).
    return Paint(
        space, Color(space, tuple(min(max(c, 0.0), 1.0) for c in components))
    )


def initial_paint(name: str, color_spaces: Object | None) -> Paint | None:
    """`cs` işlecinin seçtiği uzay ve ilk rengi. Adı kaynaklarda yoksa
    None."""
    space = _DEVICE_SPACES.get(name)

    if space is None and name != "/Pattern":
        value = None if color_spaces is None else color_spaces.get(name)

        if value is None:
            return None

        if isinstance(value, Name):
            space = _DEVICE_SPACES.get(str(value))

    if space is None:
        return _UNSUPPORTED_PAINT

    return device_paint(space, _INITIAL_COMPONENTS[space], color_spaces)


def with_color(paint: Paint, operands: tuple[Operand, ...]) -> Paint | None:
    """`sc` ve `scn`. İşlenenler uzaya uymuyorsa None."""
    if isinstance(paint.space, Unresolved):
        return paint

    if len(operands) != paint.space.value or not all(
        isinstance(value, float) for value in operands
    ):
        return None

    return device_paint(paint.space, operands, None)
