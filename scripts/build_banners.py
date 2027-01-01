"""README ile paylaşım görsellerini sitenin metinlerinden ve ekranlarından üretir.

    venv/Scripts/python.exe scripts/build_banners.py

Yazılar website/content, ekranlar website/public/screens klasöründen gelir;
ikisinden biri değiştiğinde yeniden çalıştırmak yeterlidir.
"""

import json
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QTransform,
)
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "website" / "content"
PUBLIC = ROOT / "website" / "public"
README_IMAGES = ROOT / "docs" / "images"
FONTS = ROOT / "src" / "pdf_reme" / "resources" / "fonts"
ICON = PUBLIC / "icon.svg"
FONT_FAMILY = "Plus Jakarta Sans"
LANGUAGES = ("tr", "en")

COBALT = QColor("#1f52e0")
COBALT_DEEP = QColor("#1845c9")
COBALT_DARK = QColor("#1239ad")
INK = QColor("#0f1a36")
MUTED = QColor("#4d5a76")
LINE = QColor("#d9e1f1")
WASH = QColor("#eef3ff")
WHITE = QColor("#ffffff")

SHARE_SIZE = (1200, 630)
BANNER_SIZE = (2400, 1000)
ROADMAP_SIZE = (2400, 1690)
ROADMAP_BOTTOM = 70
SCREEN_RADIUS = 14
SHADOW_STEPS = 26


def _font(size: float, weight: QFont.Weight) -> QFont:
    font = QFont(FONT_FAMILY)
    font.setPixelSize(round(size))
    font.setWeight(weight)
    if weight == QFont.Weight.Bold:
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 97.5)
    return font


def _start(size: tuple[int, int], background: QColor) -> tuple[QImage, QPainter]:
    image = QImage(*size, QImage.Format.Format_RGB32)
    image.fill(background)
    painter = QPainter(image)
    painter.setRenderHints(
        QPainter.RenderHint.Antialiasing
        | QPainter.RenderHint.TextAntialiasing
        | QPainter.RenderHint.SmoothPixmapTransform
    )
    return image, painter


def _text(
    painter: QPainter,
    box: QRectF,
    text: str,
    font: QFont,
    color: QColor,
) -> float:
    """Metni kutunun genişliğinde kaydırarak yazar, alt kenarını döndürür."""
    flags = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft
    painter.setFont(font)
    painter.setPen(color)
    used = painter.boundingRect(box, flags, text)
    painter.drawText(box, flags, text)
    return used.bottom()


def _planes(painter: QPainter, width: int, height: int) -> None:
    """Sitenin açılışındaki çapraz yüzeyler."""
    painter.setPen(Qt.PenStyle.NoPen)
    for color, points in (
        (COBALT_DEEP, ((0, 0.34), (0.22, 0.34), (0.78, 1), (0, 1))),
        (COBALT_DARK, ((0, 0.34), (0.13, 0.66), (0, 1))),
    ):
        painter.setBrush(color)
        painter.drawPolygon(
            QPolygonF([QPointF(x * width, y * height) for x, y in points])
        )


def _screen(
    painter: QPainter,
    name: str,
    corner: QPointF,
    width: float,
    angle: float,
) -> None:
    """Ekran görüntüsünü yuvarlak köşeli ve gölgeli, hafif eğik yerleştirir."""
    pixmap = QPixmap(str(PUBLIC / "screens" / f"{name}-2400.webp"))
    if pixmap.isNull():
        raise FileNotFoundError(name)

    frame = QRectF(0, 0, width, width * pixmap.height() / pixmap.width())
    painter.save()
    painter.setTransform(
        QTransform().translate(corner.x(), corner.y()).rotate(angle)
    )
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(10, 28, 87, 7))
    for step in range(SHADOW_STEPS):
        spread = step * width / 900
        painter.drawRoundedRect(
            frame.translated(0, width / 45).adjusted(
                -spread, -spread, spread, spread
            ),
            SCREEN_RADIUS + spread,
            SCREEN_RADIUS + spread,
        )
    clip = QPainterPath()
    clip.addRoundedRect(frame, SCREEN_RADIUS, SCREEN_RADIUS)
    painter.setClipPath(clip)
    painter.drawPixmap(frame, pixmap, QRectF(pixmap.rect()))
    painter.restore()


def _brand(painter: QPainter, x: float, y: float, size: float) -> None:
    QSvgRenderer(str(ICON)).render(painter, QRectF(x, y, size, size))
    font = _font(size * 0.62, QFont.Weight.Bold)
    metrics = QFontMetricsF(font)
    painter.setFont(font)
    painter.setPen(WHITE)
    painter.drawText(
        QPointF(
            x + size * 1.28,
            y + (size + metrics.capHeight()) / 2,
        ),
        "PDF-REME",
    )


def _cover(size: tuple[int, int], text: dict, language: str) -> QImage:
    width, height = size
    unit = height / 100
    image, painter = _start(size, COBALT)
    _planes(painter, width, height)
    _screen(
        painter,
        f"{language}/dashboard",
        QPointF(width * 0.565, height * 0.13),
        width * 0.6,
        -5,
    )
    left = width * 0.055
    _brand(painter, left, 11 * unit, 13 * unit)
    bottom = _text(
        painter,
        QRectF(left, 37 * unit, width * 0.5, 45 * unit),
        "\n".join(text["hero"]["title"]),
        _font(10.2 * unit, QFont.Weight.Bold),
        WHITE,
    )
    _text(
        painter,
        QRectF(left, bottom + 4 * unit, width * 0.4, 30 * unit),
        text["hero"]["text"],
        _font(4.1 * unit, QFont.Weight.Medium),
        WHITE,
    )
    painter.end()
    return image


def _share(text: dict, language: str) -> QImage:
    """Küçük yazılar pürüzlenmesin diye iki kat büyük çizip küçültür."""
    width, height = SHARE_SIZE
    return _cover((width * 2, height * 2), text, language).scaled(
        width,
        height,
        mode=Qt.TransformationMode.SmoothTransformation,
    )


def _check(painter: QPainter, x: float, y: float, color: QColor) -> None:
    painter.setPen(
        QPen(
            color,
            5,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPolyline(
        [QPointF(x, y + 12), QPointF(x + 9, y + 21), QPointF(x + 26, y + 2)]
    )


def _roadmap(text: dict) -> QImage:
    roadmap = text["roadmap"]
    width, height = ROADMAP_SIZE
    image, painter = _start(ROADMAP_SIZE, WHITE)
    margin, gap = 110, 56

    painter.fillRect(0, 0, width, 300, COBALT)
    _brand(painter, margin, 92, 116)
    title = _font(76, QFont.Weight.Bold)
    painter.setFont(title)
    painter.drawText(
        QRectF(0, 92, width - margin, 116),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        roadmap["title"],
    )

    # V1 sürümleriyle birlikte daha geniş durur.
    shares = (1.35, 1, 1, 1)
    room = (width - 2 * margin - 3 * gap) / sum(shares)
    name_font = _font(44, QFont.Weight.Bold)
    title_height = max(
        QFontMetricsF(name_font)
        .boundingRect(
            QRectF(0, 0, room * share, 200),
            Qt.TextFlag.TextWordWrap,
            version["title"],
        )
        .height()
        for version, share in zip(roadmap["versions"], shares, strict=True)
    )
    rule = 632 + title_height + 28
    x = float(margin)
    for version, share in zip(roadmap["versions"], shares, strict=True):
        column = room * share
        done = version.get("done", False)
        if done:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(WASH)
            painter.drawRoundedRect(
                QRectF(x - 44, 356, column + 72, height - 356 - ROADMAP_BOTTOM), 28, 28
            )
        _text(
            painter,
            QRectF(x, 390, column, 170),
            version["name"],
            _font(128, QFont.Weight.Bold),
            COBALT if done else QColor("#8794b3"),
        )
        state = version.get("state", roadmap["done" if done else "planned"])
        if done:
            _check(painter, x + 2, 570, COBALT)
        _text(
            painter,
            QRectF(x + (42 if done else 0), 562, column, 50),
            state,
            _font(30, QFont.Weight.DemiBold),
            COBALT if done else MUTED,
        )
        _text(
            painter,
            QRectF(x, 632, column, 140),
            version["title"],
            name_font,
            INK,
        )
        painter.setPen(QPen(LINE if not done else QColor("#c3d2f7"), 2))
        painter.drawLine(QPointF(x, rule), QPointF(x + column - 16, rule))
        bottom = rule + 28
        for item in version["items"]:
            number, line = item if done else ("", item)
            indent = 0.0
            if number:
                _text(
                    painter,
                    QRectF(x, bottom, 120, 50),
                    number,
                    _font(31, QFont.Weight.Bold),
                    COBALT,
                )
                indent = 108
            bottom = 20 + _text(
                painter,
                QRectF(x + indent, bottom, column - indent, 200),
                line,
                _font(31, QFont.Weight.Medium),
                INK if done else MUTED,
            )
        if bottom > height - ROADMAP_BOTTOM:
            raise ValueError(f"{version['name']} yol haritasına sığmıyor")
        x += column + gap
    painter.end()
    return image


def main() -> None:
    app = QGuiApplication(sys.argv)
    for path in FONTS.glob("PlusJakartaSans-*.ttf"):
        QFontDatabase.addApplicationFont(str(path))

    README_IMAGES.mkdir(parents=True, exist_ok=True)
    for language in LANGUAGES:
        text = json.loads(
            (CONTENT / f"{language}.json").read_text(encoding="utf-8")
        )
        for image, path in (
            (_share(text, language), PUBLIC / f"og-{language}.png"),
            (
                _cover(BANNER_SIZE, text, language),
                README_IMAGES / f"banner-{language}.png",
            ),
            (_roadmap(text), README_IMAGES / f"roadmap-{language}.png"),
        ):
            if not image.save(str(path)):
                raise OSError(path)
    app.quit()


if __name__ == "__main__":
    main()
