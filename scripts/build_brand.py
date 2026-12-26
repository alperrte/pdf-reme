"""brand/pdf-reme.svg dosyasından uygulama ve kurulum ikonlarını üretir.

Kullanım (proje kökünden): python scripts/build_brand.py
"""

import io
import re
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "brand" / "pdf-reme.svg"
APP_ICON = ROOT / "src" / "pdf_reme" / "resources" / "images" / "icon.png"
WINDOWS_ICON = ROOT / "packaging" / "windows" / "PDF-REME.ico"

APP_ICON_SIZE = 512
# Görev çubuğu ve başlık çubuğu küçük boyutları, masaüstü büyükleri kullanır.
# Masaüstü zemini her renkte olabildiği için orada ince beyaz kontur vardır.
PLAIN_SIZES = (16, 20, 24, 32, 40)
OUTLINED_SIZES = (48, 64, 96, 128, 256)
OUTLINE_WIDTH = 14
OUTLINE_SCALE = 0.945
OVERSAMPLING = 4


def outlined(svg: str) -> str:
    """Çizimin altına, dışına taşan beyaz bir kopyasını koyar."""
    paths = re.findall(r"<path [^>]*/>", svg)
    under = "".join(
        re.sub(
            r'fill="[^"]*"',
            f'fill="#fff" stroke="#fff" stroke-width="{OUTLINE_WIDTH}"'
            ' stroke-linejoin="round"',
            path,
            count=1,
        )
        for path in paths
    )
    start, end = svg.index(paths[0]), svg.index("</svg>")
    offset = 128 * (1 - OUTLINE_SCALE)
    return (
        f'{svg[:start]}<g transform="translate({offset} {offset})'
        f' scale({OUTLINE_SCALE})">{under}{svg[start:end]}</g></svg>'
    )


def render(svg: str, size: int) -> Image.Image:
    side = size * OVERSAMPLING
    canvas = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    canvas.save(buffer, "PNG")
    image = Image.open(io.BytesIO(buffer.data().data())).convert("RGBA")
    return image.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    svg = SOURCE.read_text(encoding="utf-8")
    render(svg, APP_ICON_SIZE).save(APP_ICON, optimize=True)

    images = [render(svg, size) for size in PLAIN_SIZES]
    images += [render(outlined(svg), size) for size in OUTLINED_SIZES]
    images[-1].save(
        WINDOWS_ICON,
        sizes=[image.size for image in images],
        append_images=images[:-1],
    )


if __name__ == "__main__":
    main()
