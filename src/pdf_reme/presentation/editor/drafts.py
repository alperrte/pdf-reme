"""Henüz uygulanmamış metin: kullanıcının yazdığı ve motorun yanıtı."""

from abc import ABC, abstractmethod
from collections.abc import Hashable
from dataclasses import dataclass, field, replace
from functools import lru_cache

from PySide6.QtCore import QRectF
from PySide6.QtGui import QTransform

from pdf_reme.application.editing.new_text import (
    FontFamily,
    NewText,
    PlacedText,
    SelectedStyle,
    TextAlignment,
    TextFormat,
)
from pdf_reme.application.editing.pages import RenderSource, SessionPage
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.application.editing.session import (
    EditPreview,
    SelectionDescription,
)
from pdf_reme.domain.document.geometry import Matrix, Point
from pdf_reme.domain.document.page_geometry import PageGeometry
from pdf_reme.domain.document.selection import TextSelection
from pdf_reme.domain.document.text import Color, ColorSpace
from pdf_reme.presentation.editor.palette import INK, MARK
from pdf_reme.presentation.editor.text_lines import TextLines

DEFAULT_SIZE = 14.0
_BYTE = 255
# Çizim, imleç ve fare aynı satırları art arda ister.
_text_lines = lru_cache(maxsize=4)(TextLines)


def rgb(name: str) -> Color:
    """"#RRGGBB" yazımından belge rengi."""
    values = tuple(bytes.fromhex(name.removeprefix("#")))

    return Color(ColorSpace.RGB, tuple(value / _BYTE for value in values))


def color_name(color: Color) -> str:
    """Belge renginin "#RRGGBB" yazımı; ekranda göstermeye yeter."""
    values = color.components

    if color.space is ColorSpace.GRAY:
        values *= 3
    elif color.space is ColorSpace.CMYK:
        *inks, black = values
        values = tuple((1 - ink) * (1 - black) for ink in inks)

    return "#" + "".join(f"{round(value * _BYTE):02X}" for value in values)


@dataclass(frozen=True)
class Answer:
    """Motorun, taslağın belirli bir haline yanıtı."""

    key: Hashable
    preview: EditPreview | None = None
    policy: FontPolicy = FontPolicy.KEEP_ORIGINAL
    # Yazı tipinde eğik biçimi olmayan harfler dik yazılacak.
    lost_italic: bool = False
    error: Exception | None = None


@dataclass
class Draft(ABC):
    page: SessionPage
    text: str
    answer: Answer | None = field(default=None, init=False)

    @property
    @abstractmethod
    def key(self) -> Hashable:
        """Motora sorulan her şey; aynıysa yanıt geçerlidir."""

    @property
    @abstractmethod
    def has_changes(self) -> bool: ...

    @property
    def is_emptied(self) -> bool:
        """Uygulanınca metin silinecek mi?"""
        return not self.text.strip()

    @property
    @abstractmethod
    def lines(self) -> TextLines: ...

    @property
    @abstractmethod
    def color(self) -> str: ...

    @abstractmethod
    def frame(self, page_rect: QRectF) -> QTransform:
        """Yazının kendi ekseninden (birim: yazı boyutu, y aşağı) ekrana."""

    @property
    def current_answer(self) -> Answer | None:
        answer = self.answer

        return answer if answer and answer.key == self.key else None

    @property
    def current_preview(self) -> EditPreview | None:
        answer = self.current_answer

        return answer.preview if answer else None

    @property
    def pictures(self) -> tuple[RenderSource, ...]:
        """Sayfanın taslakla birlikte görünümleri, yeğlenen önce."""
        preview = self.current_preview

        return (preview.source,) if preview else ()

    @property
    def error(self) -> Exception | None:
        answer = self.current_answer

        return answer.error if answer else None


@dataclass
class ReplacementDraft(Draft):
    """Belgedeki metnin yerine yazılan metin."""

    selection: TextSelection
    original: str
    style: SelectedStyle
    description: SelectionDescription
    format: TextFormat = field(default_factory=TextFormat)

    @property
    def key(self) -> Hashable:
        return self.text, self.format

    @property
    def has_changes(self) -> bool:
        return self.text != self.original or not self.format.is_empty

    @property
    def policy(self) -> FontPolicy:
        """Yazı tipini veya stilini kullanıcı seçtiyse değişmesi istenmiştir."""
        wants_font = (
            self.format.family is not None
            or self.format.is_bold is not None
            or self.format.is_italic is not None
        )

        return (
            FontPolicy.ALLOW_SUBSTITUTE
            if wants_font
            else FontPolicy.KEEP_ORIGINAL
        )

    @property
    def size(self) -> float:
        return self.format.size or self.style.size

    @property
    def is_bold(self) -> bool:
        wanted = self.format.is_bold

        return self.style.is_bold if wanted is None else wanted

    @property
    def is_italic(self) -> bool:
        wanted = self.format.is_italic

        return self.style.is_italic if wanted is None else wanted

    @property
    def color(self) -> str:
        color = self.format.color or self.style.color

        return INK if color is None else color_name(color)

    @property
    def lines(self) -> TextLines:
        return _text_lines(
            self.text,
            self.format.family or self.style.family,
            self.is_bold,
            self.is_italic,
        )

    @property
    def shown_scale(self) -> float:
        """Belgedeki yazının, ölçülen yazıya göre eni."""
        preview = self.current_preview
        width = self.lines.width

        return preview.result.new_width / width if preview and width else 1

    @property
    def shift(self) -> float:
        """Satırın devamı ne kadar kaydı; yazı boyutuna oranla."""
        preview = self.current_preview

        if preview is None or not preview.result.moved_following_text:
            return 0

        return preview.result.new_width - preview.result.old_width

    @property
    def old_width(self) -> float:
        """Seçilen metnin eni; yazılan metnin boyutuna oranla."""
        first = self.selection.glyphs[0].quad
        last = self.selection.glyphs[-1].quad

        return _distance(first.top_left, last.top_right) / self.size

    def frame(self, page_rect: QRectF) -> QTransform:
        quad = self.selection.glyphs[0].quad
        right = _direction(quad.top_left, quad.top_right)
        down = _direction(quad.top_left, quad.bottom_left)
        # Harf kutusunun boyu fonttan fonta değişir; satır ortalanır.
        height = _distance(quad.top_left, quad.bottom_left)
        shift = (height - self.lines.line_height * self.size) / 2
        origin = Point(
            quad.top_left.x + down.x * shift, quad.top_left.y + down.y * shift
        )

        return _frame(
            self.page.geometry, page_rect, origin, right, down, self.size
        )


@dataclass
class AddedTextDraft(Draft):
    """Sayfaya eklenen metin."""

    # İlk satırın üst hizasında, hizalamanın dayandığı nokta.
    position: Point
    # Sayfadaki eklenmiş metinlerin kaçıncısı; yeni metinde None.
    index: int | None = None
    # Düzenlemeye başlandığındaki hali.
    original: NewText | None = None
    family: FontFamily = FontFamily.SANS
    size: float = DEFAULT_SIZE
    rgb: Color = field(default_factory=lambda: rgb(MARK.name()))
    is_bold: bool = False
    is_italic: bool = False
    alignment: TextAlignment = TextAlignment.LEFT
    rotation: float = 0
    # Yeniden düzenlenen metnin kendisi olmadan sayfa.
    base: EditPreview | None = None

    @classmethod
    def of(
        cls, page: SessionPage, index: int, placed: PlacedText
    ) -> "AddedTextDraft":
        text = placed.text

        return cls(
            page=page,
            text=text.text,
            position=text.position,
            index=index,
            original=text,
            family=text.family,
            size=text.size,
            rgb=text.color,
            is_bold=text.is_bold,
            is_italic=text.is_italic,
            alignment=text.alignment,
            rotation=text.rotation,
        )

    @property
    def pictures(self) -> tuple[RenderSource, ...]:
        base = (self.base.source,) if self.base else ()

        return super().pictures + base

    @property
    def value(self) -> NewText | None:
        """Boş metin eklenmez; var olan metin boşaltılırsa silinir."""
        if not self.text.strip():
            return None

        return NewText(
            text=self.text,
            position=self.position,
            family=self.family,
            size=self.size,
            color=self.rgb,
            is_bold=self.is_bold,
            is_italic=self.is_italic,
            alignment=self.alignment,
            rotation=self.rotation,
        )

    @property
    def key(self) -> Hashable:
        return self.value

    @property
    def has_changes(self) -> bool:
        return self.value != self.original

    @property
    def color(self) -> str:
        return color_name(self.rgb)

    @property
    def lines(self) -> TextLines:
        return _text_lines(
            self.text,
            self.family,
            self.is_bold,
            self.is_italic,
            self.alignment,
        )

    def align(self, alignment: TextAlignment) -> None:
        """Kutu yerinde kalır, satırlar onun içinde hizalanır."""
        before = self.lines.box.left()
        self.alignment = alignment
        self.move_along(before - self.lines.box.left())

    def move_along(self, distance: float) -> None:
        """Yazı yönünde, yazı boyutuna oranla kaydırır."""
        right = Matrix.rotation(self.rotation).apply(Point(1, 0))
        self.position = Point(
            self.position.x + right.x * distance * self.size,
            self.position.y + right.y * distance * self.size,
        )

    def frame(self, page_rect: QRectF) -> QTransform:
        turn = Matrix.rotation(self.rotation)

        return _frame(
            self.page.geometry,
            page_rect,
            self.position,
            turn.apply(Point(1, 0)),
            turn.apply(Point(0, -1)),
            self.size,
        )


def with_format(
    style: SelectedStyle, current: TextFormat, **changes: object
) -> TextFormat:
    """Belgedeki değerine dönen özellik değişiklik sayılmaz."""
    changed = replace(current, **changes)
    same = {
        name: None
        for name in ("size", "is_bold", "is_italic")
        if getattr(changed, name) == getattr(style, name)
    }

    if (
        changed.color
        and style.color
        and color_name(changed.color) == color_name(style.color)
    ):
        same["color"] = None

    return replace(changed, **same)


def to_screen(geometry: PageGeometry, page_rect: QRectF) -> QTransform:
    """Sayfanın kullanıcı uzayından ekrana."""
    matrix = geometry.to_image(page_rect.width(), page_rect.height())

    return QTransform(
        matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f
    ) * QTransform.fromTranslate(page_rect.x(), page_rect.y())


def _frame(
    geometry: PageGeometry,
    page_rect: QRectF,
    origin: Point,
    right: Point,
    down: Point,
    size: float,
) -> QTransform:
    return QTransform(
        right.x * size,
        right.y * size,
        down.x * size,
        down.y * size,
        origin.x,
        origin.y,
    ) * to_screen(geometry, page_rect)


def _distance(start: Point, end: Point) -> float:
    return ((end.x - start.x) ** 2 + (end.y - start.y) ** 2) ** 0.5


def _direction(start: Point, end: Point) -> Point:
    length = _distance(start, end) or 1

    return Point((end.x - start.x) / length, (end.y - start.y) / length)
