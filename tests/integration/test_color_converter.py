"""Renk dönüşümü: sentetik belgelerle, uçtan uca."""

import hashlib
import tempfile

import numpy as np
import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, Stream, String
from pypdf import PdfReader

from pdf_reme.application.color_mode import ColorMode
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.infrastructure.pdf.color.color_converter import (
    PdfColorConverter,
)
from pdf_reme.infrastructure.pdf.color.gray_probe import INK_BLACK
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import render_page
from pdf_reme.infrastructure.pdf.pdf_output_validator import (
    PdfOutputValidator,
)
from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

GRAY = ColorMode.GRAYSCALE
INK = ColorMode.BLACK_WHITE
SIDE = 200
IMAGE_SIDE = 64
# Renklerin göze gelen parlaklığa katkısı ve kırmızınınki.
LUMA = 0.299, 0.587, 0.114
RED_GRAY = 76
DRAW_IMAGE = b"q 160 0 0 160 20 20 cm /Im Do Q"


@pytest.fixture(autouse=True)
def temp_root(tmp_path, monkeypatch, qapp):
    """Hiçbir işlem geçici dosya bırakmaz."""
    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))

    yield root

    assert list(root.iterdir()) == []


@pytest.fixture
def document(tmp_path):
    """`document(content, **resources)` tek sayfalı PDF yazar; `edit`,
    kaydetmeden önce belgeyi alır."""

    def write(content, edit=None, **resources):
        path = tmp_path / "kaynak.pdf"

        with pikepdf.new() as pdf:
            add_page(pdf, content, **resources)

            if edit is not None:
                edit(pdf)

            pdf.save(path)

        return path

    return write


def add_page(pdf, content, **resources):
    page = pdf.add_blank_page(page_size=(SIDE, SIDE))
    page.obj.Contents = pdf.make_stream(content)
    page.obj.Resources = Dictionary(
        Font=Dictionary(
            F1=Dictionary(
                Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica
            )
        ),
        **{
            category: Dictionary(
                {
                    f"/{name}": value(pdf) if callable(value) else value
                    for name, value in entries.items()
                }
            )
            for category, entries in resources.items()
        },
    )

    return page


def samples(space, pixels, **keys):
    """Ham verili görsel üreten işlev."""

    def make(pdf):
        height, width = pixels.shape[:2]

        return pdf.make_stream(
            pixels.astype(np.uint8).tobytes(),
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=width,
            Height=height,
            BitsPerComponent=8,
            ColorSpace=space(pdf) if callable(space) else space,
            **{
                name: value(pdf) if callable(value) else value
                for name, value in keys.items()
            },
        )

    return make


def solid(*color, side=IMAGE_SIDE):
    return np.full((side, side, len(color)), color, np.uint8)


def form(content, **keys):
    def make(pdf):
        return pdf.make_stream(
            content,
            Type=Name.XObject,
            Subtype=Name.Form,
            BBox=Array([0, 0, SIDE, SIDE]),
            **{
                name: value(pdf) if callable(value) else value
                for name, value in keys.items()
            },
        )

    return make


def convert(source, mode, token=None):
    target = source.with_name(f"{mode}.pdf")
    before = hashlib.sha256(source.read_bytes()).digest()
    steps = []
    summary = PdfColorConverter().convert(
        source, target, mode, token or CancellationToken(), steps.append
    )

    assert hashlib.sha256(source.read_bytes()).digest() == before
    assert steps == sorted(steps)
    assert steps[-1] == 1.0

    if summary.changed:
        PdfOutputValidator().validate_recolored(source, target)
    else:
        assert not target.exists()

    return target, summary


def pixels(path, index=0):
    with open_document(path) as opened:
        return render_page(opened, index, (SIDE, SIDE), annotations=True)[..., :3].astype(int)


def is_colorless(image):
    return int((image.max(axis=2) - image.min(axis=2)).max()) <= 1


def colored_objects(path):
    """Dosyada kalan görsellerin gri olmayan renk uzayları."""
    found = []

    with pikepdf.open(path) as pdf:
        for item in pdf.objects:
            if not isinstance(item, Stream):
                continue

            if item.get("/Subtype") == Name.Image:
                space = item.get("/ColorSpace")

                if space is None or item.get("/ImageMask", False):
                    continue

                base = space[1] if isinstance(space, Array) else space

                if base != Name.DeviceGray:
                    found.append(base)

    return found


# ----------------------------------------------------------------------
# Çizim ve yazı
# ----------------------------------------------------------------------


def test_text_stays_text_and_vectors_stay_vectors(document):
    source = document(
        b"1 0 0 rg 20 20 60 60 re f 0 0 1 RG 4 w 100 20 m 180 100 l S "
        b"BT /F1 18 Tf 0 .5 0 rg 20 150 Td (Merhaba renk) Tj ET"
    )
    target, summary = convert(source, GRAY)
    image = pixels(target)

    assert summary.changed
    assert summary.source_size_bytes == source.stat().st_size
    assert (summary.gray_pages, summary.original_color_pages) == (0, 0)
    assert is_colorless(image)
    assert abs(image[150, 50, 0] - RED_GRAY) <= 12
    assert PdfReader(target).pages[0].extract_text() == "Merhaba renk"

    with pikepdf.open(target) as pdf:
        assert "/XObject" not in pdf.pages[0].Resources
        assert b"re f" in pdf.pages[0].Contents.read_bytes()


def test_black_white_keeps_faint_text_and_clears_faint_areas(document):
    source = document(
        b"1 .9 .6 rg 0 0 200 200 re f "
        b"BT /F1 40 Tf .9 .6 .6 rg 20 120 Td (Soluk) Tj ET "
        b".1 .1 .5 rg 20 20 160 60 re f"
    )
    target, summary = convert(source, INK)
    image = pixels(target)

    assert summary.gray_pages == 0
    assert is_colorless(image)
    assert image[5, 5, 0] == 255
    assert image[150, 100, 0] == 0
    # Soluk yazı siyah basılır.
    assert image[50:80, 20:130].min() == 0


def test_document_without_color_is_left_alone(document):
    source = document(b".4 g 20 20 60 60 re f BT /F1 9 Tf (a) Tj ET")
    _, summary = convert(source, GRAY)

    assert not summary.changed


def test_pages_that_need_no_change_keep_their_content(document):
    source = document(
        b"1 0 0 rg 20 20 60 60 re f",
        edit=lambda pdf: add_page(pdf, b".4 g  20 20 60 60 re f"),
    )
    target, _ = convert(source, GRAY)

    with pikepdf.open(target) as pdf:
        assert pdf.pages[1].Contents.read_bytes() == (
            b".4 g  20 20 60 60 re f"
        )


# ----------------------------------------------------------------------
# Renk uzayları ve görseller
# ----------------------------------------------------------------------


def tint(alternate, *full):
    def make(pdf):
        return Array(
            [
                Name.Separation,
                Name("/Ozel"),
                alternate,
                Dictionary(
                    FunctionType=2,
                    Domain=Array([0, 1]),
                    C0=Array([0] * len(full)),
                    C1=Array(list(full)),
                    N=1,
                ),
            ]
        )

    return make


def icc(pdf):
    from PIL import ImageCms

    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))

    return Array(
        [
            Name.ICCBased,
            pdf.make_stream(
                profile.tobytes(), N=3, Alternate=Name.DeviceRGB
            ),
        ]
    )


@pytest.mark.parametrize(
    ("space", "color"),
    [
        (Name.DeviceRGB, (255, 0, 0)),
        (Name.DeviceCMYK, (255, 0, 0, 0)),
        (icc, (255, 0, 0)),
        (tint(Name.DeviceCMYK, 0, 1, 0, 0), (255,)),
        (
            Array(
                [
                    Name.Indexed,
                    Name.DeviceRGB,
                    1,
                    String(b"\x00\xff\x00\xff\x00\x00"),
                ]
            ),
            (1,),
        ),
    ],
    ids=["rgb", "cmyk", "icc", "separation", "indexed"],
)
def test_image_of_every_color_space(document, space, color):
    source = document(
        b"0 0 1 rg 0 0 5 5 re f " + DRAW_IMAGE,
        XObject={"Im": samples(space, solid(*color))},
    )
    target, _ = convert(source, GRAY)
    before, after = pixels(source), pixels(target)

    assert not is_colorless(before[100:101, 100:101])
    assert is_colorless(after)
    luma = before[100, 100] @ LUMA
    # Baskı renklerinin siyahı ekranda koyu gridir; gri çıktıda tam siyah.
    darkest = (luma - INK_BLACK) * 255 / (255 - INK_BLACK)
    assert darkest - 4 <= after[100, 100, 0] <= luma + 4
    assert colored_objects(target) == []


def test_page_colors_of_special_spaces(document):
    source = document(
        b"/Sp cs 1 scn 20 20 60 60 re f /Icc cs 1 0 0 scn 100 20 60 60 re f",
        ColorSpace={"Sp": tint(Name.DeviceCMYK, 1, 0, 0, 0), "Icc": icc},
    )
    target, _ = convert(source, GRAY)
    image = pixels(target)

    assert is_colorless(image)
    assert image[150, 50, 0] < 200
    assert abs(image[150, 130, 0] - RED_GRAY) <= 12

    with pikepdf.open(target) as pdf:
        assert "/ColorSpace" not in pdf.pages[0].Resources


def test_photo_keeps_its_size_and_gets_smaller(document):
    rows, columns = np.mgrid[:256, :256]
    photo = np.dstack([rows, columns, 255 - rows])
    source = document(
        DRAW_IMAGE, XObject={"Im": samples(Name.DeviceRGB, photo)}
    )
    target, _ = convert(source, GRAY)

    with pikepdf.open(target) as pdf:
        image = pdf.pages[0].Resources.XObject.Im

        assert (image.Width, image.Height) == (256, 256)
        assert image.ColorSpace == Name.DeviceGray

    assert target.stat().st_size < source.stat().st_size


def test_color_key_becomes_a_mask(document):
    picture = solid(255, 0, 0)
    picture[:, : IMAGE_SIDE // 2] = 255, 255, 0
    source = document(
        b"0 .6 0 rg 0 0 200 200 re f " + DRAW_IMAGE,
        XObject={
            "Im": samples(
                Name.DeviceRGB,
                picture,
                Mask=Array([255, 255, 255, 255, 0, 0]),
            )
        },
    )
    target, _ = convert(source, GRAY)
    image = pixels(target)

    # Saydam yarıda zemin, diğerinde görsel görünür.
    assert abs(image[100, 50, 0] - image[5, 5, 0]) <= 2
    assert abs(image[100, 150, 0] - RED_GRAY) <= 12


def test_transparency_mask_is_kept(document):
    alpha = np.zeros((IMAGE_SIDE, IMAGE_SIDE, 1))
    alpha[:, IMAGE_SIDE // 2 :] = 255
    source = document(
        DRAW_IMAGE,
        XObject={
            "Im": samples(
                Name.DeviceRGB,
                solid(255, 0, 0),
                SMask=samples(Name.DeviceGray, alpha),
            )
        },
    )
    target, _ = convert(source, GRAY)
    image = pixels(target)

    assert image[100, 50, 0] == 255
    assert abs(image[100, 150, 0] - RED_GRAY) <= 12


def test_premultiplied_image_falls_back_to_gray(document):
    source = document(
        DRAW_IMAGE,
        XObject={
            "Im": samples(
                Name.DeviceRGB,
                solid(255, 0, 0),
                SMask=samples(
                    Name.DeviceGray,
                    np.full((IMAGE_SIDE, IMAGE_SIDE, 1), 255),
                    Matte=Array([0, 0, 0]),
                ),
            )
        },
    )
    target, summary = convert(source, INK)

    assert (summary.gray_pages, summary.original_color_pages) == (1, 0)
    assert abs(pixels(target)[100, 100, 0] - RED_GRAY) <= 12


def text_like(side):
    """Yan yana, eni ve yeri düzensiz harf benzeri lekeler."""
    picture = np.full((side, side), 255)
    random = np.random.default_rng(5)

    for x, y, width in random.integers(3, side - 20, (400, 3)):
        picture[y : y + 14, x : x + 3 + width % 7] = 0

    return picture


def dithered(side):
    noise = np.random.default_rng(3).random((side, side))
    noise[:, ::2] = np.tile([0.0, 1.0], side // 2)[:, None]

    return np.where(noise > 0.5, 255, 0)


@pytest.mark.parametrize(
    ("picture", "codec"),
    [(text_like, Name.CCITTFaxDecode), (dithered, Name.FlateDecode)],
)
def test_black_white_image_uses_the_smaller_encoding(
    document, picture, codec
):
    gray = picture(400)
    source = document(
        DRAW_IMAGE,
        XObject={
            "Im": samples(Name.DeviceRGB, np.dstack([gray, gray, gray]))
        },
    )
    target, _ = convert(source, INK)

    with pikepdf.open(target) as pdf:
        image = pdf.pages[0].Resources.XObject.Im

        assert image.BitsPerComponent == 1
        assert image.Filter == codec


def test_inline_image_is_converted(document):
    data = bytes([255, 0, 0] * 4)
    source = document(
        b"q 160 0 0 160 20 20 cm BI /W 2 /H 2 /BPC 8 /CS /RGB ID "
        + data
        + b" EI Q"
    )
    target, _ = convert(source, GRAY)
    image = pixels(target)

    assert is_colorless(image)
    assert abs(image[100, 100, 0] - RED_GRAY) <= 12


# ----------------------------------------------------------------------
# İç içe çizimler
# ----------------------------------------------------------------------


def test_forms_patterns_shadings_and_type3_fonts(document):
    def tile(pdf):
        return pdf.make_stream(
            b"1 0 0 rg 0 0 5 5 re f 0 0 1 rg 5 5 5 5 re f",
            Type=Name.Pattern,
            PatternType=1,
            PaintType=1,
            TilingType=1,
            BBox=Array([0, 0, 10, 10]),
            XStep=10,
            YStep=10,
            Resources=Dictionary(),
        )

    shading = Dictionary(
        ShadingType=2,
        ColorSpace=Name.DeviceRGB,
        Coords=Array([100, 0, 200, 0]),
        Function=Dictionary(
            FunctionType=2,
            Domain=Array([0, 1]),
            C0=Array([1, 0, 0]),
            C1=Array([0, 0, 1]),
            N=1,
        ),
    )

    def type3(pdf):
        return Dictionary(
            Type=Name.Font,
            Subtype=Name.Type3,
            FontBBox=Array([0, 0, 1000, 1000]),
            FontMatrix=Array([0.001, 0, 0, 0.001, 0, 0]),
            CharProcs=Dictionary(
                kutu=pdf.make_stream(
                    b"1000 0 d0 0 1 0 rg 0 0 900 900 re f"
                )
            ),
            Encoding=Dictionary(
                Type=Name.Encoding, Differences=Array([97, Name.kutu])
            ),
            FirstChar=97,
            LastChar=97,
            Widths=Array([1000]),
            Resources=Dictionary(),
        )

    def add_type3(pdf):
        pdf.pages[0].Resources.Font.F3 = pdf.make_indirect(type3(pdf))

    source = document(
        b"/Pattern cs /P0 scn 0 0 90 90 re f "
        b"q 110 0 90 90 re W n /S0 sh Q /Fm Do "
        b"BT /F3 60 Tf 110 110 Td (a) Tj ET",
        edit=add_type3,
        Pattern={"P0": tile},
        Shading={"S0": shading},
        XObject={
            "Fm": form(
                b"/In Do",
                Resources=lambda pdf: Dictionary(
                    XObject=Dictionary(
                        In=form(
                            b"1 0 1 rg 10 110 80 80 re f",
                            Resources=Dictionary(),
                        )(pdf)
                    )
                ),
            )
        },
    )
    before = pixels(source)
    target, summary = convert(source, GRAY)
    after = pixels(target)

    assert not is_colorless(before)
    assert is_colorless(after)
    assert summary.original_color_pages == 0

    # Her parça, rengi gibi parlaklığını da koruyarak yerinde durur.
    luma = before @ LUMA
    assert abs(after[..., 0] - luma).mean() < 6

    with pikepdf.open(target) as pdf:
        assert "/Fm" in pdf.pages[0].Resources.XObject


def test_shared_form_is_written_once(document):
    def share(pdf):
        shared = pdf.pages[0].Resources.XObject.Fm
        add_page(pdf, b"/Fm Do", XObject={"Fm": shared})

    source = document(
        b"/Fm Do",
        edit=share,
        XObject={"Fm": form(b"1 0 0 rg 10 10 80 80 re f")},
    )
    target, _ = convert(source, GRAY)

    with pikepdf.open(target) as pdf:
        first, second = (page.Resources.XObject.Fm for page in pdf.pages)

        assert first.objgen == second.objgen


def test_colorless_parts_keep_the_resources_they_borrow_from_the_page(document):
    """Eski dosyalarda çizim nesnesi, sayfanın kaynaklarını kullanabilir."""
    text = b"BT /F1 40 Tf 20 20 Td (Metin) Tj ET"

    def borrow(pdf):
        fonts = pdf.pages[0].Resources.Font
        fonts.F3 = pdf.make_indirect(
            Dictionary(
                Type=Name.Font,
                Subtype=Name.Type3,
                FontBBox=Array([0, 0, 200, 200]),
                FontMatrix=Array([0.01, 0, 0, 0.01, 0, 0]),
                CharProcs=Dictionary(
                    a=pdf.make_stream(b"200 0 d0 " + text)
                ),
                Encoding=Dictionary(
                    Type=Name.Encoding, Differences=Array([97, Name.a])
                ),
                FirstChar=97,
                LastChar=97,
                Widths=Array([200]),
            )
        )

    source = document(
        b"1 0 0 rg 0 150 200 50 re f 0 g /Fm Do "
        b"BT /F3 50 Tf 10 90 Td (a) Tj ET",
        edit=borrow,
        XObject={"Fm": form(text)},
    )
    target, summary = convert(source, GRAY)

    assert summary.original_color_pages == 0
    assert is_colorless(pixels(target))

    with pikepdf.open(target) as pdf:
        resources = pdf.pages[0].Resources

        for user in (resources.XObject.Fm, resources.Font.F3):
            assert user.Resources.Font.F1.BaseFont == Name.Helvetica


def test_private_editor_data_of_a_form_is_dropped(document):
    source = document(
        b"/Fm Do",
        XObject={
            "Fm": form(
                b"1 0 0 rg 10 10 80 80 re f",
                PieceInfo=lambda pdf: Dictionary(
                    Editor=Dictionary(
                        Private=samples(Name.DeviceRGB, solid(9, 99, 200))(
                            pdf
                        )
                    )
                ),
            )
        },
    )
    target, _ = convert(source, GRAY)

    assert colored_objects(source) == [Name.DeviceRGB]
    assert colored_objects(target) == []


def test_structure_tree_follows_the_new_objects(document):
    def tag(pdf):
        resources = pdf.pages[0].Resources.XObject
        root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
        root.K = pdf.make_indirect(
            Dictionary(
                Type=Name.StructElem,
                S=Name.Figure,
                P=root,
                Pg=pdf.pages[0].obj,
                Alt=String("Resim"),
                K=Array(
                    [
                        Dictionary(
                            Type=Name.MCR,
                            Stm=resources.Fm,
                            MCID=0,
                        ),
                        Dictionary(Type=Name.OBJR, Obj=resources.Im),
                    ]
                ),
            )
        )
        pdf.Root.StructTreeRoot = root

    source = document(
        b"/Fm Do " + DRAW_IMAGE,
        edit=tag,
        XObject={
            "Fm": form(b"1 0 0 rg 10 10 80 80 re f"),
            "Im": samples(Name.DeviceRGB, solid(200, 20, 20)),
        },
    )
    target, _ = convert(source, GRAY)

    with pikepdf.open(target) as pdf:
        kids = pdf.Root.StructTreeRoot.K.K
        drawn = pdf.pages[0].Resources.XObject

        assert kids[0].Stm.objgen == drawn.Fm.objgen
        assert kids[1].Obj.objgen == drawn.Im.objgen

    assert colored_objects(target) == []


# ----------------------------------------------------------------------
# Sayfanın çevresi
# ----------------------------------------------------------------------


def test_annotations_links_and_fields_survive(document):
    def annotate(pdf):
        page = pdf.pages[0]
        field = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Widget,
                FT=Name.Tx,
                T=String("ad"),
                V=String("Ada"),
                DA=String("/F1 12 Tf 0 0 1 rg"),
                Rect=Array([10, 10, 90, 40]),
                MK=Dictionary(BG=Array([1, 1, 0]), BC=Array([1, 0, 0])),
                AP=Dictionary(
                    N=form(b"1 1 0 rg 0 0 200 200 re f")(pdf),
                ),
            )
        )
        link = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Link,
                Rect=Array([100, 100, 180, 120]),
                C=Array([0, 0, 1]),
                Border=Array([0, 0, 2]),
                A=Dictionary(
                    S=Name.URI, URI=String("https://example.com/")
                ),
            )
        )
        page.obj.Annots = Array([field, link])
        page.obj.Thumb = samples(Name.DeviceRGB, solid(9, 9, 90, side=8))(
            pdf
        )
        pdf.Root.AcroForm = pdf.make_indirect(
            Dictionary(Fields=Array([field]))
        )

        with pdf.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("Baş", 0))

    source = document(b"1 0 0 rg 60 60 20 20 re f", edit=annotate)
    target, _ = convert(source, GRAY)

    assert is_colorless(pixels(target))
    assert colored_objects(target) == []

    with pikepdf.open(target) as pdf:
        field, link = pdf.pages[0].Annots

        assert str(field.V) == "Ada"
        assert str(link.A.URI) == "https://example.com/"
        assert len(link.C) == 1
        assert "/Thumb" not in pdf.pages[0]
        assert b"rg" not in field.AP.N.read_bytes()


def test_page_that_cannot_be_read_keeps_its_colors(document):
    source = document(
        b"1 0 0 rg 20 20 60 60 re f",
        edit=lambda pdf: add_page(
            pdf, b"1 0 0 rg 20 20 60 60 re f /Yok cs .3 .4 .5 sc"
        ),
    )
    target, summary = convert(source, INK)

    assert summary.changed
    assert (summary.gray_pages, summary.original_color_pages) == (0, 1)
    assert is_colorless(pixels(target, 0))
    assert np.array_equal(pixels(target, 1), pixels(source, 1))


@pytest.mark.parametrize(
    "broken",
    [
        {"BitsPerComponent": 0},
        {"BitsPerComponent": -3},
        {"Decode": pikepdf.Object.parse(b"[0 1" + b"0" * 400 + b".0]")},
        {"Width": 0},
    ],
    ids=["bits_0", "bits_negative", "decode_huge", "width_0"],
)
@pytest.mark.parametrize("mode", [GRAY, INK], ids=["gray", "ink"])
def test_impossible_image_never_stops_the_conversion(document, broken, mode):
    def damage(pdf):
        for key, value in broken.items():
            pdf.pages[0].Resources.XObject.Im[f"/{key}"] = value

    palette = Array(
        [Name.Indexed, Name.DeviceRGB, 1, String(b"\xff\0\0\0\0\xff")]
    )
    source = document(
        DRAW_IMAGE,
        edit=damage,
        XObject={
            "Im": samples(palette, np.zeros((IMAGE_SIDE, IMAGE_SIDE)))
        },
    )
    target, summary = convert(source, mode)

    if summary.changed:
        assert is_colorless(pixels(target))
    else:
        assert summary.original_color_pages == 1


def test_self_drawing_form_is_refused(document):
    def loop(pdf):
        drawn = pdf.pages[0].Resources.XObject.Fm
        drawn.Resources = Dictionary(XObject=Dictionary(Fm=drawn))

    source = document(
        b"1 0 0 rg 9 9 9 9 re f /Fm Do",
        edit=loop,
        XObject={"Fm": form(b"1 0 0 rg /Fm Do")},
    )
    _, summary = convert(source, GRAY)

    assert not summary.changed
    assert summary.original_color_pages == 1


def test_details_that_would_vanish_turn_the_page_gray(document):
    # Koyu zemindeki kareler siyah-beyazda zeminle aynı siyah olur.
    source = document(
        b".05 .05 .3 rg 0 0 200 200 re f .4 .4 .9 rg "
        + b" ".join(
            b"%d %d 45 45 re f" % (x, y)
            for x in range(5, 200, 50)
            for y in range(5, 200, 50)
        )
    )
    target, summary = convert(source, INK)
    image = pixels(target)

    assert (summary.gray_pages, summary.original_color_pages) == (1, 0)
    assert is_colorless(image)
    assert image[172, 27, 0] - image[2, 2, 0] > 60


def test_cancel_stops_the_conversion(document):
    source = document(b"1 0 0 rg 20 20 60 60 re f")
    token = CancellationToken()
    token.cancel()

    with pytest.raises(CompressionCancelled):
        PdfColorConverter().convert(
            source,
            source.with_name("c.pdf"),
            GRAY,
            token,
            lambda ratio: None,
        )
