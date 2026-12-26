"""brand/pdf-reme.svg dosyasından uygulama, kurulum ve site ikonlarını üretir.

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
WIZARD_SOURCE = ROOT / "brand" / "installer.svg"
WIZARD_ASSETS = ROOT / "packaging" / "windows" / "assets"
WEBSITE_ASSETS = ROOT / "website" / "public"

APP_ICON_SIZE = 512
# Görev çubuğu ve başlık çubuğu küçük boyutları, masaüstü büyükleri kullanır.
# Masaüstü zemini her renkte olabildiği için orada ince beyaz kontur vardır.
PLAIN_SIZES = (16, 20, 24, 32, 40)
OUTLINED_SIZES = (48, 64, 96, 128, 256)
OUTLINE_WIDTH = 14
OUTLINE_SCALE = 0.945
OVERSAMPLING = 4
# Inno Setup'ın %100-%250 ekran ölçekleri için önerdiği boyutlar.
WIZARD_SIZES = ((164, 314), (246, 459), (328, 604), (410, 797))
WIZARD_ICON_SIZES = (58, 92, 119, 147)
# İkon pencerenin köşesine yapışmasın.
WIZARD_ICON_VIEWBOX = 'viewBox="-48 -48 352 352"'

FAVICON_SIZES = (16, 32, 48)
# iOS saydam alanı siyaha boyar; ikon burada marka mavisinin üstünde durur.
TOUCH_ICON_SIZE = 180
TOUCH_ICON_MARGIN = 26
BRAND_BLUE = "#1f52e0"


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


def render(svg: str, width: int, height: int) -> Image.Image:
    canvas = QImage(
        width * OVERSAMPLING,
        height * OVERSAMPLING,
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    renderer.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatioByExpanding)
    renderer.render(painter)
    painter.end()

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    canvas.save(buffer, "PNG")
    image = Image.open(io.BytesIO(buffer.data().data())).convert("RGBA")
    return image.resize((width, height), Image.Resampling.LANCZOS)


def main() -> None:
    svg = SOURCE.read_text(encoding="utf-8")
    render(svg, APP_ICON_SIZE, APP_ICON_SIZE).save(APP_ICON, optimize=True)

    images = [render(svg, size, size) for size in PLAIN_SIZES]
    images += [render(outlined(svg), size, size) for size in OUTLINED_SIZES]
    images[-1].save(
        WINDOWS_ICON,
        sizes=[image.size for image in images],
        append_images=images[:-1],
    )

    wizard = WIZARD_SOURCE.read_text(encoding="utf-8")
    for width, height in WIZARD_SIZES:
        render(wizard, width, height).convert("RGB").save(
            WIZARD_ASSETS / f"wizard-{width}.png", optimize=True
        )
    padded = svg.replace('viewBox="0 0 256 256"', WIZARD_ICON_VIEWBOX)
    for size in WIZARD_ICON_SIZES:
        render(padded, size, size).save(
            WIZARD_ASSETS / f"wizard-icon-{size}.png", optimize=True
        )

    build_website_icons(outlined(svg))


def build_website_icons(svg: str) -> None:
    (WEBSITE_ASSETS / "icon.svg").write_text(svg, encoding="utf-8", newline="\n")

    images = [render(svg, size, size) for size in FAVICON_SIZES]
    images[-1].save(
        WEBSITE_ASSETS / "favicon.ico",
        sizes=[image.size for image in images],
        append_images=images[:-1],
    )

    touch = Image.new("RGB", (TOUCH_ICON_SIZE, TOUCH_ICON_SIZE), BRAND_BLUE)
    size = TOUCH_ICON_SIZE - 2 * TOUCH_ICON_MARGIN
    icon = render(svg, size, size)
    touch.paste(icon, (TOUCH_ICON_MARGIN, TOUCH_ICON_MARGIN), icon)
    touch.save(WEBSITE_ASSETS / "apple-touch-icon.png", optimize=True)


if __name__ == "__main__":
    main()
