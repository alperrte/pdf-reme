"""Yazılmakta olan metnin satırları; paketli yazı tipleriyle ölçülür."""

from functools import cache
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import (
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QPainter,
    QTextLayout,
    QTextOption,
)

from pdf_reme.application.editing.new_text import FontFamily, TextAlignment

_FONTS = Path(__file__).parents[2] / "resources" / "fonts"
FAMILY_NAMES = {
    FontFamily.SANS: "Liberation Sans",
    FontFamily.SERIF: "Liberation Serif",
    FontFamily.MONO: "Liberation Mono",
}
# Satırlar bu piksel boyutunda dizilir ve yazı boyutuna ölçeklenir; böylece
# genişlikler yakınlaştırmaya göre yuvarlanmaz.
_LAYOUT_SIZE = 100
_ALIGNED_PART = {
    TextAlignment.LEFT: 0.0,
    TextAlignment.CENTER: 0.5,
    TextAlignment.RIGHT: 1.0,
}


@cache
def _load_fonts() -> None:
    for path in _FONTS.glob("Liberation*.ttf"):
        QFontDatabase.addApplicationFont(str(path))


def packaged_font(family: FontFamily, bold: bool, italic: bool) -> QFont:
    _load_fonts()
    font = QFont(FAMILY_NAMES[family])
    font.setBold(bold)
    font.setItalic(italic)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)

    return font


def wrapped(text: str, family: FontFamily, width: float) -> str:
    """Metin, satırları yazı boyutuna oranla `width` genişliğini aşmayacak
    biçimde bölünmüş halde."""
    font = packaged_font(family, bold=False, italic=False)
    font.setPixelSize(_LAYOUT_SIZE)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    lines: list[str] = []

    for paragraph in text.split("\n"):
        layout = QTextLayout(paragraph, font)
        layout.setTextOption(option)
        layout.beginLayout()

        while (line := layout.createLine()).isValid():
            line.setLineWidth(width * _LAYOUT_SIZE)
            start = line.textStart()
            part = paragraph[start : start + line.textLength()]
            lines.append(part.rstrip())

        layout.endLayout()

        if not paragraph:
            lines.append("")

    return "\n".join(lines)


class TextLines:
    """Ölçüler yazı boyutuna oranladır; y aşağı doğru artar, 0 ilk satırın
    üstüdür. x, hizalamanın dayandığı noktadan ölçülür."""

    def __init__(
        self,
        text: str,
        family: FontFamily,
        bold: bool,
        italic: bool,
        alignment: TextAlignment = TextAlignment.LEFT,
    ) -> None:
        font = packaged_font(family, bold, italic)
        font.setPixelSize(_LAYOUT_SIZE)
        metrics = QFontMetricsF(font)
        self.line_height = metrics.height() / _LAYOUT_SIZE
        self._layouts: list[QTextLayout] = []
        self._starts: list[int] = []
        start = 0

        for line in text.split("\n"):
            layout = QTextLayout(line, font)
            layout.beginLayout()
            layout.createLine().setNumColumns(max(1, len(line)))
            layout.endLayout()
            self._layouts.append(layout)
            self._starts.append(start)
            start += len(line) + 1

        self._widths = [
            layout.lineAt(0).naturalTextWidth() / _LAYOUT_SIZE
            if layout.text()
            else 0.0
            for layout in self._layouts
        ]
        self._part = _ALIGNED_PART[alignment]

    @property
    def width(self) -> float:
        return max(self._widths)

    @property
    def box(self) -> QRectF:
        return QRectF(
            -self._part * self.width,
            0,
            self.width,
            self.line_height * len(self._layouts),
        )

    def paint(self, painter: QPainter) -> None:
        """Ressamın birimi yazı boyutu kadar olmalıdır."""
        painter.save()
        painter.scale(1 / _LAYOUT_SIZE, 1 / _LAYOUT_SIZE)

        for row, layout in enumerate(self._layouts):
            layout.draw(
                painter,
                QPointF(self._left(row), row * self.line_height)
                * _LAYOUT_SIZE,
            )

        painter.restore()

    def caret(self, position: int) -> QPointF:
        """Metindeki yerin üst noktası."""
        row = max(
            row for row, start in enumerate(self._starts) if start <= position
        )
        x = self._layouts[row].lineAt(0).cursorToX(position - self._starts[row])

        # PySide, konumla birlikte düzelttiği sırayı da döndürür.
        if isinstance(x, tuple):
            x = x[0]

        return QPointF(
            self._left(row) + x / _LAYOUT_SIZE, row * self.line_height
        )

    def position_at(self, point: QPointF) -> int:
        row = min(
            max(int(point.y() // self.line_height), 0), len(self._layouts) - 1
        )
        line = self._layouts[row].lineAt(0)

        return self._starts[row] + line.xToCursor(
            (point.x() - self._left(row)) * _LAYOUT_SIZE
        )

    def selection_boxes(self, start: int, end: int) -> list[QRectF]:
        boxes = []

        for row, first in enumerate(self._starts):
            last = first + len(self._layouts[row].text())
            low, high = max(start, first), min(end, last)

            if low < high:
                left, right = self.caret(low), self.caret(high)
                boxes.append(
                    QRectF(
                        left.x(),
                        left.y(),
                        right.x() - left.x(),
                        self.line_height,
                    )
                )

        return boxes

    def _left(self, row: int) -> float:
        return -self._part * self._widths[row]
