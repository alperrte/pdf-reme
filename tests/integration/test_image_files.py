"""Dosyadan okunan ve dosyaya yazılan görseller."""

from io import BytesIO

import numpy as np
import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name
from PIL import Image, ImageCms

from pdf_reme.application.editing.images import (
    ExportLoss,
    ExportMode,
    ImageFormat,
    ImagePlacement,
    Picture,
)
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Box, Matrix
from pdf_reme.infrastructure.pdf.editing import working_document
from tests.integration.editing_samples import open_session, write_document
from tests.integration.image_samples import (
    BLUE,
    GREEN,
    RED,
    YELLOW,
    change,
    color_at,
    file_bytes,
    image_object,
    is_near,
    jpeg_object,
    picture_page,
    quarters,
    render,
    rgba_page,
    select,
    soft_mask,
)
from tests.integration.test_image_resources import (
    stencil_document,
    triangle_document,
)

WHITE = (255, 255, 255)
PLACE = ImagePlacement(Matrix(200, 0, 0, 200, 100, 400))


@pytest.fixture
def blank(tmp_path):
    return write_document(tmp_path / "blank.pdf", picture_page())


def inserted(source, data, place=PLACE):
    """Eklenmiş görsel, kaydedilen dosya ve sayfadaki görünümü."""
    result = source.with_name("inserted.pdf")

    with open_session(source) as session:
        image = session.load_image(data)
        session.insert_image(0, image, place)
        session.save_as(result)

    with pikepdf.open(result) as pdf:
        (stream,) = pdf.pages[0].obj.Resources.XObject.values()
        entries = dict(stream.items())
        raw = stream.read_raw_bytes()

        if "/SMask" in entries:
            entries["/SMask"] = entries["/SMask"].read_bytes()

    return image, entries, raw, render(result)


@pytest.mark.parametrize("kind", ["PNG", "WEBP", "BMP", "TIFF"])
def test_formats_without_loss(blank, kind):
    options = {"lossless": True} if kind == "WEBP" else {}
    image, _, _, pixels = inserted(
        blank, file_bytes(quarters(), kind, **options)
    )

    assert image.format.value.upper() == kind
    assert color_at(pixels, 110, 590) == RED
    assert color_at(pixels, 290, 590) == GREEN
    assert color_at(pixels, 110, 410) == BLUE


@pytest.mark.parametrize("progressive", [False, True])
def test_jpeg_data_is_embedded_as_it_is(blank, progressive):
    picture = Image.effect_noise((300, 200), 60).convert("RGB")
    exif = Image.Exif()
    exif[0x010E] = "Gizli açıklama"
    data = file_bytes(
        picture,
        "JPEG",
        quality=85,
        progressive=progressive,
        exif=exif,
        comment=b"not",
    )
    image, entries, raw, _ = inserted(blank, data)

    assert image.format is ImageFormat.JPEG
    assert entries["/Filter"] == "/DCTDecode"
    # Pikseller yeniden sıkıştırılmaz, kişisel üst veri taşınmaz.
    assert b"Gizli" not in raw
    assert b"not" not in raw[:200]
    assert raw.endswith(data[-4000:])
    with Image.open(BytesIO(raw)) as found, Image.open(BytesIO(data)) as old:
        assert np.array_equal(np.asarray(found), np.asarray(old))


def test_data_after_the_first_picture_is_dropped(blank):
    data = file_bytes(quarters(), "JPEG")
    _, _, raw, _ = inserted(blank, data + b"ikinci resim" * 50)

    assert raw.endswith(b"\xff\xd9")


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "TIFF", "WEBP"])
@pytest.mark.parametrize("orientation", range(1, 9))
def test_camera_orientation(blank, orientation, kind):
    """Telefonun yan kaydettiği fotoğraf doğru yönde görünür."""
    exif = Image.Exif()
    exif[0x0112] = orientation
    stored = quarters(size=64).resize((64, 32))
    options = {} if kind == "TIFF" else {"quality": 95}
    data = file_bytes(stored, kind, exif=exif, **options)
    image, _, _, pixels = inserted(blank, data)

    with Image.open(BytesIO(data)) as opened:
        from PIL import ImageOps

        shown = ImageOps.exif_transpose(opened)

    assert (image.width, image.height) == shown.size
    assert (image.picture.width, image.picture.height) == shown.size

    for x, y in ((0.1, 0.1), (0.9, 0.1), (0.1, 0.9), (0.9, 0.9)):
        wanted = shown.getpixel((int(shown.width * x), int(shown.height * y)))
        assert is_near(color_at(pixels, 100 + 200 * x, 600 - 200 * y), wanted)


def test_cropping_a_turned_photo(blank):
    exif = Image.Exif()
    exif[0x0112] = 6
    data = file_bytes(quarters(), "JPEG", exif=exif, quality=95)
    _, _, _, pixels = inserted(
        blank, data, ImagePlacement(PLACE.matrix, Box(0, 0.5, 0.5, 1))
    )

    # 90° dönen görselin sol üstünde, saklanan halin sol altı durur.
    assert is_near(color_at(pixels, 110, 590), BLUE)
    assert is_near(color_at(pixels, 290, 590), WHITE)


def test_partial_transparency_is_kept(blank):
    picture = quarters().convert("RGBA")
    picture.putalpha(128)
    image, entries, _, pixels = inserted(blank, file_bytes(picture))

    assert image.has_transparency
    assert set(entries["/SMask"][1:40]) == {128}
    half = tuple((value + 255) // 2 for value in RED)
    assert is_near(color_at(pixels, 110, 590), half, 3)


def test_an_opaque_alpha_channel_is_not_stored(blank):
    image, entries, _, _ = inserted(
        blank, file_bytes(quarters().convert("RGBA"))
    )

    assert not image.has_transparency
    assert "/SMask" not in entries


def test_a_palette_picture_with_a_transparent_color(blank):
    picture = quarters().quantize(4, dither=Image.Dither.NONE)
    clear = picture.getpixel((0, 0))
    _, _, _, pixels = inserted(
        blank, file_bytes(picture, transparency=clear)
    )

    assert is_near(color_at(pixels, 110, 590), WHITE)
    assert is_near(color_at(pixels, 290, 590), GREEN)


def test_sixteen_bit_gray(blank):
    values = np.full((20, 20), 0x8000, np.uint16)
    _, _, _, pixels = inserted(blank, file_bytes(Image.fromarray(values)))

    assert is_near(color_at(pixels, 200, 500), (128, 128, 128), 2)


def test_a_transparent_shade_of_sixteen_bit_gray(blank):
    values = np.full((20, 20), 0x8000, np.uint16)
    values[:, :10] = 0x1234
    image, _, _, pixels = inserted(
        blank, file_bytes(Image.fromarray(values), transparency=0x1234)
    )

    assert image.has_transparency
    assert is_near(color_at(pixels, 110, 500), (255, 255, 255), 2)
    assert is_near(color_at(pixels, 290, 500), (128, 128, 128), 2)


def test_cmyk_jpeg(blank):
    data = file_bytes(quarters().convert("CMYK"), "JPEG", quality=95)
    _, entries, _, pixels = inserted(blank, data)

    assert entries["/ColorSpace"] == "/DeviceCMYK"
    assert is_near(color_at(pixels, 110, 590), RED, 60)


def test_a_color_profile_is_kept(blank):
    """sRGB dışındaki profiller gömülür."""
    profile = (
        ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
        .tobytes()
        .replace(*(name.encode("utf-16-be") for name in ("sRGB", "aRGB")))
        .replace(b"sRGB built-in", b"aRGB built-in")
    )
    _, entries, _, pixels = inserted(
        blank, file_bytes(quarters(), icc_profile=profile)
    )

    assert entries["/ColorSpace"][0] == "/ICCBased"
    assert is_near(color_at(pixels, 110, 590), RED, 3)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"metin",
        file_bytes(quarters())[:-60],
        file_bytes(quarters(), "GIF"),
        b"\x89PNG\r\n\x1a\n" + b"\0" * 40,
    ],
)
def test_unusable_files(blank, data):
    with open_session(blank) as session:
        with pytest.raises(EditRefusedError) as refused:
            session.load_image(data)

        assert refused.value.reasons == {EditRefusalReason.IMAGE_UNREADABLE}


def test_missing_and_huge_files(blank, tmp_path):
    bomb = Image.new("1", (30_000, 30_000))

    with open_session(blank) as session:
        for source, reason in (
            (tmp_path / "yok.png", EditRefusalReason.IMAGE_UNREADABLE),
            (file_bytes(bomb), EditRefusalReason.IMAGE_TOO_LARGE),
        ):
            with pytest.raises(EditRefusedError) as refused:
                session.load_image(source)

            assert refused.value.reasons == {reason}


def test_the_same_file_is_stored_once(blank, tmp_path):
    with open_session(blank) as session:
        for number in range(3):
            session.insert_image(
                0,
                session.load_image(file_bytes(quarters())),
                ImagePlacement(
                    Matrix(100, 0, 0, 100, 60 + 120 * number, 300)
                ),
            )

        session.save_as(tmp_path / "result.pdf")

    with pikepdf.open(tmp_path / "result.pdf") as pdf:
        objects = pdf.pages[0].obj.Resources.XObject
        assert len({item.objgen for item in objects.values()}) == 1


def exported(session, tmp_path, mode, name, index=0):
    target = tmp_path / name
    session.export_image(select(session, index), mode, target)

    with Image.open(target) as image:
        image.load()

    return image


def test_the_original_jpeg_is_written_unchanged(tmp_path):
    with pikepdf.new() as pdf:
        item = jpeg_object(pdf, quarters())
        data = item.read_raw_bytes()
        picture_page(("Im0", item, (100, 0, 0, 100, 100, 400)))(pdf)
        pdf.save(tmp_path / "source.pdf")

    with open_session(tmp_path / "source.pdf") as session:
        # Kırpılmış alan özgün görselde durur.
        change(session, crop=Box(0, 0.5, 0.5, 1))
        exported(session, tmp_path, ExportMode.ORIGINAL, "photo.jpg")
        assert (tmp_path / "photo.jpg").read_bytes() == data

        whole = exported(session, tmp_path, ExportMode.ORIGINAL, "photo.png")
        assert whole.size == (40, 40)

        visible = exported(session, tmp_path, ExportMode.VISIBLE, "part.png")
        assert visible.size == (20, 20)
        assert is_near(visible.convert("RGB").getpixel((10, 10)), RED)


def test_the_visible_picture_is_turned_like_the_page(tmp_path):
    """Dönmüş sayfadaki aynalanmış görsel, ekranda göründüğü yöndedir."""
    source = write_document(
        tmp_path / "source.pdf",
        picture_page(
            ("Im0", quarters(), (-100, 0, 0, 100, 200, 400)), rotation=90
        ),
    )

    with open_session(source) as session:
        image = exported(session, tmp_path, ExportMode.VISIBLE, "a.png")
        found = [
            image.convert("RGB").getpixel(point)
            for point in ((2, 2), (37, 2), (2, 37), (37, 37))
        ]

    # Ekran görüntüsünden: aynalanınca YEŞİL KIRMIZI / SARI MAVİ, sonra 90°.
    assert found == [YELLOW, GREEN, BLUE, RED]


def test_exported_transparency(tmp_path):
    source = write_document(tmp_path / "source.pdf", rgba_page())

    with open_session(source) as session:
        png = exported(session, tmp_path, ExportMode.ORIGINAL, "a.png")
        assert png.mode == "RGBA"
        assert png.getpixel((1, 5))[:3] == RED
        jpeg = exported(session, tmp_path, ExportMode.ORIGINAL, "a.jpg")
        assert jpeg.mode == "RGB"


def test_an_exported_stencil_has_its_color(tmp_path):
    with open_session(stencil_document(tmp_path / "s.pdf")) as session:
        image = exported(session, tmp_path, ExportMode.ORIGINAL, "a.png")

    assert is_near(image.getpixel((2, 2)), (26, 153, 64, 255), 2)
    assert image.getpixel((12, 2))[3] == 0


def test_a_shaped_frame_cannot_be_exported_as_seen(tmp_path):
    with open_session(triangle_document(tmp_path / "s.pdf")) as session:
        exported(session, tmp_path, ExportMode.ORIGINAL, "a.png")

        with pytest.raises(EditRefusedError) as refused:
            exported(session, tmp_path, ExportMode.VISIBLE, "b.png")

        assert refused.value.reasons == {EditabilityReason.COMPLEX_CLIP}

    assert not (tmp_path / "b.png").exists()


def _photo_page(tmp_path, image, as_jpeg2000=False, **entries):
    with pikepdf.new() as pdf:
        item = jpeg_object(pdf, image, **entries)

        if as_jpeg2000:
            data = file_bytes(image, "JPEG2000")
            item.write(data, filter=Name.JPXDecode)

        picture_page(("Im0", item, (100, 0, 0, 100, 100, 400)))(pdf)
        pdf.save(tmp_path / "source.pdf")

    return tmp_path / "source.pdf", item


@pytest.mark.parametrize(
    "space", ["cmyk", "separation", "jpeg2000", "jpeg2000-gamma"]
)
def test_an_exported_photo_keeps_the_colors_of_the_page(tmp_path, space):
    """Aynı baytlar dosyada başka renkte görünecekse yeniden yazılır."""
    image = quarters().convert("CMYK" if space == "cmyk" else "L")
    entries = {}

    if space != "cmyk":
        entries["ColorSpace"] = Array(
            [
                Name.Separation,
                Name.Black,
                Name.DeviceGray,
                Dictionary(
                    FunctionType=2,
                    Domain=Array([0, 1]),
                    C0=Array([1]),
                    C1=Array([0]),
                    N=1,
                ),
            ]
        )

    if space == "jpeg2000-gamma":
        entries["ColorSpace"] = Array(
            [
                Name.CalGray,
                Dictionary(WhitePoint=Array([0.95, 1, 1.09]), Gamma=3),
            ]
        )

    is_jpeg2000 = space.startswith("jpeg2000")
    source, _ = _photo_page(
        tmp_path, image, as_jpeg2000=is_jpeg2000, **entries
    )

    with open_session(source) as session:
        name = "a.jp2" if is_jpeg2000 else "a.jpg"
        photo = exported(session, tmp_path, ExportMode.ORIGINAL, name)
        png = exported(session, tmp_path, ExportMode.ORIGINAL, "a.png")

    page = render(source)

    for picture in (photo, png):
        pixels = np.asarray(picture.convert("RGB")).astype(int)

        for x, y in ((0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75)):
            seen = color_at(page, 100 + 100 * x, 500 - 100 * y)
            assert is_near(pixels[int(40 * y), int(40 * x)], seen, 12)


def test_a_jpeg_2000_photo_in_srgb_is_exported_as_it_is(tmp_path):
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
    image = quarters()

    with pikepdf.new() as pdf:
        stream = pdf.make_stream(profile.tobytes(), N=3)
        item = jpeg_object(
            pdf, image, ColorSpace=Array([Name.ICCBased, stream])
        )
        data = file_bytes(image, "JPEG2000")
        item.write(data, filter=Name.JPXDecode)
        picture_page(("Im0", item, (100, 0, 0, 100, 100, 400)))(pdf)
        pdf.save(tmp_path / "source.pdf")

    with open_session(tmp_path / "source.pdf") as session:
        exported(session, tmp_path, ExportMode.ORIGINAL, "a.jp2")

    assert (tmp_path / "a.jp2").read_bytes() == data


@pytest.mark.parametrize("fault", ["unreadable", "too-large"])
def test_a_photo_with_a_broken_profile_is_still_exported(tmp_path, fault):
    with pikepdf.new() as pdf:
        profile = pdf.make_stream(bytes(17_000_000), N=3)

        if fault == "unreadable":
            profile.write(b"bozuk", filter=Name.FlateDecode)

        item = jpeg_object(
            pdf, quarters(), ColorSpace=Array([Name.ICCBased, profile])
        )
        data = item.read_raw_bytes()
        picture_page(("Im0", item, (100, 0, 0, 100, 100, 400)))(pdf)
        pdf.save(tmp_path / "source.pdf")

    with open_session(tmp_path / "source.pdf") as session:
        exported(session, tmp_path, ExportMode.ORIGINAL, "a.jpg")

    assert (tmp_path / "a.jpg").read_bytes() == data


def _losses(source, target, mode=ExportMode.ORIGINAL):
    with open_session(source) as session:
        return session.export_image(select(session), mode, target)


def _cal_gray(gamma):
    return Array(
        [
            Name.CalGray,
            Dictionary(WhitePoint=Array([0.95, 1, 1.09]), Gamma=gamma),
        ]
    )


def test_a_16_bit_gray_photo_is_exported_as_it_is(tmp_path):
    """Dosyanın gri tonu sayfadakine yakınsa derinliği de korunur."""
    steps = np.linspace(0, 65_535, 1_600).astype(np.uint16).reshape(40, 40)
    deep = Image.fromarray(steps)
    source, _ = _photo_page(
        tmp_path, quarters().convert("L"), ColorSpace=_cal_gray(2.2)
    )
    data = file_bytes(deep, "JPEG2000")

    with pikepdf.open(source, allow_overwriting_input=True) as pdf:
        item = pdf.pages[0].obj.Resources.XObject.Im0
        item.write(data, filter=Name.JPXDecode)
        pdf.save(source)

    assert _losses(source, tmp_path / "a.jp2") == set()
    assert (tmp_path / "a.jp2").read_bytes() == data
    # PNG 8 bitle yazılır; derinlik kaybı söylenir.
    assert _losses(source, tmp_path / "a.png") == {ExportLoss.BIT_DEPTH}


@pytest.mark.parametrize("bits", [8, 16])
def test_what_a_raw_image_loses_is_told(tmp_path, bits):
    samples = bytes(range(0, 256, 2))[:16] * (4 * bits // 8 * 2)

    def build(pdf):
        item = pdf.make_stream(
            samples[: 4 * 4 * 3 * bits // 8],
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=4,
            Height=4,
            BitsPerComponent=bits,
            ColorSpace=Name.DeviceRGB,
        )
        picture_page(("Im0", item, (100, 0, 0, 100, 100, 400)))(pdf)

    source = write_document(tmp_path / "source.pdf", build)
    expected = {ExportLoss.BIT_DEPTH} if bits == 16 else set()

    for mode in ExportMode:
        assert _losses(source, tmp_path / f"{mode.value}.png", mode) == (
            expected
        )


def test_the_loss_of_the_color_space_is_told(tmp_path):
    source, _ = _photo_page(tmp_path, quarters().convert("CMYK"))

    for name in ("a.png", "a.jpg"):
        assert _losses(source, tmp_path / name) == {ExportLoss.COLOR_SPACE}


def test_a_copied_picture_is_inserted_without_loss(blank):
    """Panodaki ham pikseller, aynı görselin PNG'si gibi eklenir."""
    image = quarters(size=30).convert("RGBA")
    image.putpixel((3, 4), (10, 20, 30, 128))
    see_through = Picture(30, 30, image.tobytes())
    plain = Picture(30, 30, quarters(size=30).convert("RGBA").tobytes())

    with open_session(blank) as session:
        session.insert_image(0, session.load_image(see_through), PLACE)
        session.insert_image(
            0,
            session.load_image(plain),
            ImagePlacement(Matrix(200, 0, 0, 200, 100, 100)),
        )
        session.save_as(blank.with_name("result.pdf"))

    with pikepdf.open(blank.with_name("result.pdf")) as pdf:
        first, second = pdf.pages[0].obj.Resources.XObject.values()
        assert first.read_bytes() == image.convert("RGB").tobytes()
        assert first.SMask.read_bytes() == image.getchannel("A").tobytes()
        assert second.read_bytes() == quarters(size=30).tobytes()
        assert "/SMask" not in second


def test_the_file_format_follows_the_name(tmp_path):
    source = write_document(tmp_path / "source.pdf", rgba_page())

    with open_session(source) as session:
        for suffix, kind in (
            (".png", "PNG"),
            (".jpeg", "JPEG"),
            (".jp2", "JPEG2000"),
        ):
            image = exported(
                session, tmp_path, ExportMode.ORIGINAL, f"a{suffix}"
            )
            assert image.format == kind

        with pytest.raises(ValueError, match="webp"):
            exported(session, tmp_path, ExportMode.ORIGINAL, "a.webp")

    assert not (tmp_path / "a.webp").exists()


def test_a_refused_copy_gives_its_memory_back(tmp_path, monkeypatch):
    noise = np.random.default_rng(3).integers(0, 255, (80, 80, 3), np.uint8)
    source = write_document(
        tmp_path / "source.pdf",
        picture_page(
            ("Im0", Image.fromarray(noise), (100, 0, 0, 100, 100, 400))
        ),
    )
    target = write_document(tmp_path / "target.pdf", rgba_page())
    place = ImagePlacement(Matrix(100, 0, 0, 100, 300, 200))

    with open_session(source) as first, open_session(target) as second:
        copy = first.copy_image(select(first))
        monkeypatch.setattr(working_document, "_NEW_OBJECT_BYTES", 5_000)

        for _ in range(2):
            with pytest.raises(EditRefusedError) as refused:
                second.insert_image(0, copy, place)

            assert refused.value.reasons == {EditRefusalReason.SESSION_FULL}

        change(second, by=Matrix.translation(5, 0))
        monkeypatch.undo()

        # Reddedilen kopya sonradan yine kullanılabilir.
        second.insert_image(0, copy, place)
        second.save_as(tmp_path / "result.pdf")

    with pikepdf.open(tmp_path / "result.pdf") as pdf:
        stored = [
            bytes(item.read_bytes())
            for item in pdf.pages[0].obj.Resources.XObject.values()
        ]
        assert noise.tobytes() in stored


def test_exporting_never_overwrites(tmp_path):
    source = write_document(tmp_path / "source.pdf", rgba_page())
    target = tmp_path / "a.png"
    target.write_bytes(b"eski")

    with open_session(source) as session, pytest.raises(FileExistsError):
        session.export_image(select(session), ExportMode.ORIGINAL, target)

    assert target.read_bytes() == b"eski"
    assert {item.name for item in tmp_path.iterdir()} == {
        "source.pdf",
        "a.png",
    }


def test_unreadable_data_blocks_only_what_needs_it(tmp_path):
    """Çözülemeyen görsel taşınabilir, silinebilir; kaydedilemez."""

    def build(pdf):
        item = image_object(pdf, quarters(), SMask=soft_mask(pdf, quarters()))
        item.write(b"bozuk", filter=pikepdf.Name.JPXDecode)
        picture_page(("Im0", item, (100, 0, 0, 100, 100, 400)))(pdf)

    source = write_document(tmp_path / "source.pdf", build)

    with open_session(source) as session:
        with pytest.raises(EditRefusedError):
            exported(session, tmp_path, ExportMode.ORIGINAL, "a.png")

        assert not (tmp_path / "a.png").exists()
        session.change_image(select(session), None)
