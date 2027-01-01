"""Görsel düzenleme testlerinin ortak, sentetik belgeleri."""

from io import BytesIO
from math import ceil, floor

import numpy as np
import pikepdf
from pikepdf import Array, Dictionary, Name
from PIL import Image
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.editing.images import (
    ImageChange,
    ImagePlacement,
    ImageSelection,
)
from pdf_reme.domain.document.geometry import Matrix
from tests.integration.editing_samples import TURKISH_LETTERS, EmbeddedFont, add_page

RED, GREEN, BLUE, YELLOW = (
    (220, 30, 30),
    (30, 160, 60),
    (30, 60, 200),
    (240, 200, 40),
)
TITLE = "Aylık faaliyet özeti"
FOOTER = "Sayfa altı açıklaması"


def quarters(
    top_left=RED, top_right=GREEN, low_left=BLUE, low_right=YELLOW, size=40
):
    """Dört köşesi ayrı renkte; yönü ve kırpması gözle ayrılır."""
    pixels = np.zeros((size, size, 3), np.uint8)
    half = size // 2
    pixels[:half, :half] = top_left
    pixels[:half, half:] = top_right
    pixels[half:, :half] = low_left
    pixels[half:, half:] = low_right

    return Image.fromarray(pixels)


def image_object(pdf, image, **entries):
    spaces = {"RGB": Name.DeviceRGB, "L": Name.DeviceGray}

    if image.mode == "CMYK":
        spaces["CMYK"] = Name.DeviceCMYK

    return pdf.make_indirect(
        pdf.make_stream(
            image.tobytes(),
            {
                "/Type": Name.XObject,
                "/Subtype": Name.Image,
                "/Width": image.width,
                "/Height": image.height,
                "/BitsPerComponent": 8,
                "/ColorSpace": spaces[image.mode],
                **{f"/{key}": value for key, value in entries.items()},
            },
        )
    )


def jpeg_object(pdf, image, **entries):
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=92)
    stream = image_object(pdf, image, **entries)
    stream.write(buffer.getvalue(), filter=Name.DCTDecode)

    return stream


def draw(name, *matrix):
    return b"q %s cm /%s Do Q" % (
        " ".join(map(str, matrix)).encode(),
        name.encode(),
    )


def picture_page(*drawings, rotation=0, lines=((740, TITLE), (60, FOOTER))):
    """Metni ve verilen görselleri olan sayfa.

    Çizim ya (ad, görsel, matris) üçlüsü ya da (ad, nesne, komut) olur.
    """

    def build(pdf):
        font = EmbeddedFont(pdf, TURKISH_LETTERS)
        objects, parts = {}, []

        for top, line in lines:
            parts.append(
                b"BT /F1 14 Tf 1 0 0 1 60 %d Tm " % top
                + font.show(line)
                + b" ET"
            )

        for name, image, where in drawings:
            if isinstance(image, Image.Image):
                image = image_object(pdf, image)

            objects[name] = image
            parts.append(
                where if isinstance(where, bytes) else draw(name, *where)
            )

        add_page(
            pdf, b"\n".join(parts), xobjects=objects, F1=font.object
        ).Rotate = rotation

    return build


def images(session, page=0):
    return session.page(page).images


def select(session, index=0, page=0):
    return ImageSelection(session.page(page).content.page, index)


def placement(session, index=0, page=0):
    return images(session, page)[index].placement


def change(session, index=0, page=0, *, by=None, crop=..., **options):
    """Görseli kullanıcı uzayında `by` ile dönüştürür."""
    old = placement(session, index, page)
    session.change_image(
        select(session, index, page),
        ImageChange(
            ImagePlacement(
                old.matrix @ (by or Matrix.identity()),
                old.crop if crop is ... else crop,
            )
        ),
        **options,
    )


def file_bytes(image, kind="PNG", **options):
    buffer = BytesIO()
    image.save(buffer, kind, **options)

    return buffer.getvalue()


def render(path, page=0, scale=1.0):
    document = QPdfDocument(None)
    document.load(str(path))
    size = document.pagePointSize(page)
    image = document.render(
        page,
        QSize(round(size.width() * scale), round(size.height() * scale)),
    ).convertToFormat(QImage.Format.Format_RGBA8888)
    document.close()
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(
        image.height(), image.bytesPerLine()
    )[:, : image.width() * 4]
    pixels = pixels.reshape(image.height(), image.width(), 4).astype(float)
    alpha = pixels[..., 3:] / 255

    return pixels[..., :3] * alpha + 255 * (1 - alpha)


def color_at(pixels, x, y):
    """Dönmemiş sayfada, punto cinsinden konumun rengi."""
    height = pixels.shape[0]

    return tuple(round(value) for value in pixels[floor(height - y), floor(x)])


def is_near(color, wanted, tolerance=14):
    return all(
        abs(found - value) <= tolerance
        for found, value in zip(color, wanted, strict=True)
    )


def changed_box(before, after, tolerance=6):
    """Farklı piksellerin y'si yukarı bakan kutusu; yoksa None."""
    rows, columns = np.nonzero((abs(before - after) > tolerance).any(axis=2))

    if not rows.size:
        return None

    height = before.shape[0]

    return (
        int(columns.min()),
        int(height - rows.max() - 1),
        ceil(columns.max() + 1),
        int(height - rows.min()),
    )


def image_data(path, page=0):
    """Sayfanın görsel kaynaklarının ham verileri, adlarına göre."""
    with pikepdf.open(path) as pdf:
        objects = pdf.pages[page].obj.Resources.get("/XObject", Dictionary())

        return {
            name: stream.read_raw_bytes() for name, stream in objects.items()
        }


def soft_mask(pdf, image):
    return image_object(pdf, image.convert("L"))


def rgba_page(name="Im0", matrix=(200, 0, 0, 150, 100, 400)):
    """Soldan sağa saydamlaşan görsel."""

    def build(pdf):
        gradient = Image.linear_gradient("L").rotate(90).resize((40, 40))
        item = image_object(
            pdf, quarters(), SMask=soft_mask(pdf, gradient)
        )
        picture_page((name, item, matrix))(pdf)

    return build


def box_array(*values):
    return Array(values)
