"""Paylaşılan, iç içe veya sıra dışı kaynaklarda duran görseller."""

import zlib

import numpy as np
import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name
from PIL import Image

from pdf_reme.application.editing.images import (
    ExportMode,
    ImageAction,
    ImageChange,
    ImagePlacement,
)
from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Box, Matrix
from tests.integration.editing_samples import (
    TURKISH_LETTERS,
    EmbeddedFont,
    add_page,
    make_form,
    open_session,
    page_text,
    write_document,
)
from tests.integration.image_samples import (
    BLUE,
    GREEN,
    RED,
    change,
    changed_box,
    color_at,
    draw,
    file_bytes,
    image_data,
    image_object,
    images,
    is_near,
    picture_page,
    placement,
    quarters,
    render,
    rgba_page,
    select,
)

LOGO = (60, 0, 0, 60, 480, 740)
WHITE = (255, 255, 255)
STRIPES = quarters(GREEN, GREEN, GREEN, GREEN)


def replacement(session, index=0, page=0, color=BLUE):
    session.change_image(
        select(session, index, page),
        ImageChange(
            placement(session, index, page),
            session.load_image(file_bytes(quarters(*[color] * 4))),
        ),
    )


def logo_document(path, pages=50, *, shares_resources=False):
    with pikepdf.new() as pdf:
        logo = image_object(pdf, quarters())

        for _ in range(pages):
            picture_page(("Logo", logo, LOGO))(pdf)

        if shares_resources:
            shared = pdf.make_indirect(pdf.pages[0].obj.Resources)

            for page in pdf.pages:
                page.obj.Resources = shared

        pdf.save(path)

    return path


@pytest.mark.parametrize("shares_resources", [False, True])
def test_one_page_of_a_shared_logo(tmp_path, shares_resources):
    source = logo_document(
        tmp_path / "source.pdf", shares_resources=shares_resources
    )
    result = tmp_path / "result.pdf"

    with open_session(source) as session:
        assert session.describe_image(select(session, page=2)).is_shared
        replacement(session, page=2)
        session.save_as(result)

    with pikepdf.open(source) as old, pikepdf.open(result) as new:
        logo = old.pages[0].obj.Resources.XObject.Logo.read_raw_bytes()
        kept = set()

        for number, page in enumerate(new.pages):
            objects = page.obj.Resources.XObject

            if number != 2:
                assert objects.Logo.read_raw_bytes() == logo
                kept.add(objects.Logo.objgen)

        # Öbür 49 sayfa aynı nesneyi paylaşmayı sürdürür.
        assert len(kept) == 1
        assert len(new.objects) < len(old.objects) + 12

    for page, color in ((0, RED), (1, RED), (2, BLUE), (3, RED), (49, RED)):
        assert is_near(color_at(render(result, page), 485, 795), color)


def test_one_use_on_the_same_page(tmp_path):
    """Aynı ad, farklı boyda ve dönmüş üç kullanım."""
    source = write_document(
        tmp_path / "source.pdf",
        picture_page(
            ("Im0", quarters(), (100, 0, 0, 100, 80, 500)),
            ("Im0", quarters(), (0, 150, -150, 0, 400, 450)),
            ("Im0", quarters(), (50, 0, 0, 50, 80, 300)),
        ),
    )

    with open_session(source) as session:
        before = [image.placement for image in images(session)]
        replacement(session, index=1)
        after = [image.placement for image in images(session)]
        assert after == before
        session.save_as(tmp_path / "result.pdf")

    left, bottom, right, top = changed_box(
        render(source), render(tmp_path / "result.pdf")
    )
    assert left >= 249 and bottom >= 449 and right <= 401 and top <= 601


def test_copies_of_a_page_change_independently(tmp_path):
    source = logo_document(tmp_path / "source.pdf", 2)

    with open_session(source) as session:
        session.duplicate_pages([0])
        copied = session.order[1]
        session.change_image(select(session, page=copied), None)
        assert len(images(session, session.order[0])) == 1
        assert not images(session, copied)
        session.save_as(tmp_path / "result.pdf")

    for page, color in ((0, RED), (1, WHITE), (2, RED)):
        assert is_near(
            color_at(render(tmp_path / "result.pdf", page), 485, 795), color
        )


def form_document(path):
    """İki sayfada, iki kez çizilen formun içindeki formda bir görsel."""

    with pikepdf.new() as pdf:
        font = EmbeddedFont(pdf, TURKISH_LETTERS)
        inner = make_form(
            pdf,
            draw("Im0", 80, 0, 0, 80, 10, 10),
            Resources=Dictionary(
                XObject=Dictionary({"/Im0": image_object(pdf, quarters())})
            ),
        )
        outer = make_form(
            pdf,
            b"BT /F1 12 Tf 10 110 Td " + font.show("Form yazısı") + b" ET\n"
            b"q 1 0 0 1 20 0 cm /Inner Do Q",
            Resources=Dictionary(
                XObject=Dictionary({"/Inner": inner}),
                Font=Dictionary({"/F1": font.object}),
            ),
        )

        for _ in range(2):
            add_page(
                pdf,
                b"q 1 0 0 1 50 500 cm /Outer Do Q "
                b"q 1 0 0 1 300 200 cm /Outer Do Q",
                xobjects={"Outer": outer},
            )

        pdf.save(path)

    return path


@pytest.mark.parametrize("action", ["replace", "move", "delete", "crop"])
def test_one_use_inside_nested_shared_forms(tmp_path, action):
    source = form_document(tmp_path / "source.pdf")
    result = tmp_path / "result.pdf"

    with open_session(source) as session:
        assert len(images(session)) == 2
        assert session.describe_image(select(session)).is_shared
        text = page_text(session)

        if action == "replace":
            replacement(session)
        elif action == "move":
            change(session, by=Matrix.translation(100, 0))
        elif action == "delete":
            session.change_image(select(session), None)
        else:
            change(session, crop=Box(0, 0, 1, 0.5))

        assert page_text(session) == text
        session.save_as(result)

    left, bottom, right, top = changed_box(render(source), render(result))
    assert left >= 79 and bottom >= 509 and right <= 261 and top <= 591
    assert changed_box(render(source, 1), render(result, 1)) is None


def test_an_inline_image(tmp_path):
    pixels = quarters(size=16)
    data = zlib.compress(pixels.tobytes())
    command = (
        b"q 120 0 0 120 100 400 cm BI /W 16 /H 16 /CS /RGB /BPC 8 /F /Fl "
        b"/L %d ID %s EI Q" % (len(data), data)
    )

    def build(pdf):
        add_page(pdf, command)

    source = write_document(tmp_path / "source.pdf", build)

    with open_session(source) as session:
        change(session, by=Matrix.translation(60, 0))
        change(session, crop=Box(0, 0.5, 1, 1))
        session.save_as(tmp_path / "moved.pdf")
        replacement(session)
        session.save_as(tmp_path / "replaced.pdf")
        session.change_image(select(session), None)
        assert not images(session)

    page = render(tmp_path / "moved.pdf")
    assert is_near(color_at(page, 165, 515), RED)
    assert is_near(color_at(page, 165, 410), WHITE)
    assert is_near(color_at(render(tmp_path / "replaced.pdf"), 165, 515), BLUE)


@pytest.mark.parametrize("is_predicted", [False, True])
def test_an_inline_image_with_short_names_is_copied(tmp_path, is_predicted):
    """`/D` ve `/DP` yalnız satır içi görselde geçerli kısaltmalardır."""
    rows = np.asarray(quarters(size=16)).reshape(16, 48)

    if is_predicted:
        # PNG "Up": her satırın üsttekinden farkı.
        steps = np.diff(rows, axis=0, prepend=np.zeros((1, 48), np.uint8))
        data = b"".join(b"\x02" + step.tobytes() for step in steps)
        names = b"/DP [<</Predictor 15 /Colors 3 /Columns 16>>]"
    else:
        data = (255 - rows).tobytes()
        names = b"/D [1 0 1 0 1 0]"

    command = (
        b"q 100 0 0 100 100 400 cm BI /W 16 /H 16 /CS /RGB /BPC 8 /F [/Fl] "
        b"%s /I false ID %s EI Q" % (names, zlib.compress(data))
    )
    source = write_document(
        tmp_path / "source.pdf", lambda pdf: add_page(pdf, command)
    )

    with open_session(source) as session:
        copied = session.copy_image(select(session))
        session.insert_image(
            0,
            copied,
            ImagePlacement(
                copied.placement.matrix @ Matrix.translation(200, 0)
            ),
        )
        session.save_as(tmp_path / "result.pdf")
        session.export_image(
            select(session), ExportMode.ORIGINAL, tmp_path / "image.png"
        )

    pixels = render(tmp_path / "result.pdf")
    assert is_near(color_at(pixels, 110, 490), RED)
    assert np.allclose(pixels[:, 100:200], pixels[:, 300:400], atol=2)

    with Image.open(tmp_path / "image.png") as exported:
        assert is_near(exported.convert("RGB").getpixel((0, 0)), RED, 1)


def test_comments_around_the_image(tmp_path):
    command = (
        b"% before\nq %% Do /Im0 Do Q\n200 0 0 200 100 400 cm % place\r"
        b"/Im0 Do % after\nQ % end"
    )
    source = write_document(
        tmp_path / "source.pdf", picture_page(("Im0", quarters(), command))
    )

    with open_session(source) as session:
        change(session, by=Matrix.translation(50, 0))
        session.save_as(tmp_path / "result.pdf")

    pixels = render(tmp_path / "result.pdf")
    assert is_near(color_at(pixels, 160, 590), RED)
    assert is_near(color_at(pixels, 110, 590), WHITE)


def test_transparency_moves_with_the_image(tmp_path):
    source = write_document(tmp_path / "source.pdf", rgba_page())
    result = tmp_path / "result.pdf"

    with open_session(source) as session:
        assert session.describe_image(select(session)).has_transparency
        change(session, by=Matrix.translation(50, -100))
        session.save_as(result)

    old, new = render(source), render(result)
    assert np.allclose(old[292:442, 100:300], new[392:542, 150:350], atol=2)


def test_an_old_mask_does_not_hide_the_replacement(tmp_path):
    source = write_document(tmp_path / "source.pdf", rgba_page())
    result = tmp_path / "result.pdf"

    with open_session(source) as session:
        replacement(session)
        assert not session.describe_image(select(session)).has_transparency
        session.save_as(result)

    for x in (105, 200, 295):
        assert is_near(color_at(render(result), x, 475), BLUE)


def stencil_document(path):
    pixels = np.zeros((16, 16), bool)
    pixels[:, :8] = True

    def build(pdf):
        stencil = pdf.make_stream(
            np.packbits(~pixels, axis=1).tobytes(),
            {
                "/Type": Name.XObject,
                "/Subtype": Name.Image,
                "/Width": 16,
                "/Height": 16,
                "/BitsPerComponent": 1,
                "/ImageMask": True,
            },
        )
        picture_page(
            (
                "Im0",
                stencil,
                b"q 0.1 0.6 0.25 rg 100 0 0 100 100 400 cm /Im0 Do Q",
            )
        )(pdf)

    return write_document(path, build)


def test_a_stencil_keeps_its_color(tmp_path):
    source = stencil_document(tmp_path / "source.pdf")
    green = (26, 153, 64)

    with open_session(source) as session:
        change(session, by=Matrix.translation(50, 0))
        copied = session.copy_image(select(session))
        session.insert_image(
            0, copied, ImagePlacement(Matrix(100, 0, 0, 100, 350, 200))
        )
        session.save_as(tmp_path / "result.pdf")

    pixels = render(tmp_path / "result.pdf")
    assert is_near(color_at(pixels, 160, 450), green)
    assert is_near(color_at(pixels, 240, 450), WHITE)
    assert is_near(color_at(pixels, 360, 250), green)
    assert is_near(color_at(pixels, 440, 250), WHITE)


def test_an_existing_rectangular_clip_moves_with_the_image(tmp_path):
    """Üreticilerin kırpması: dikdörtgen `W n` ve ardından görsel."""
    command = b"q 100 400 100 200 re W n 200 0 0 200 100 400 cm /Im0 Do Q"
    source = write_document(
        tmp_path / "source.pdf", picture_page(("Im0", quarters(), command))
    )

    with open_session(source) as session:
        assert placement(session).crop == Box(0, 0, 0.5, 1)
        change(session, by=Matrix.translation(200, 0))
        session.save_as(tmp_path / "moved.pdf")
        change(session, crop=None)
        session.save_as(tmp_path / "whole.pdf")

    pixels = render(tmp_path / "moved.pdf")
    assert is_near(color_at(pixels, 310, 590), RED)
    assert is_near(color_at(pixels, 410, 590), WHITE)
    assert is_near(color_at(render(tmp_path / "whole.pdf"), 410, 590), GREEN)


def triangle_document(path):
    command = (
        b"q 100 400 m 300 400 l 200 600 l h W n "
        b"200 0 0 200 100 400 cm /Im0 Do Q"
    )

    return write_document(path, picture_page(("Im0", quarters(), command)))


def test_a_shaped_clip_follows_but_is_not_recropped(tmp_path):
    source = triangle_document(tmp_path / "source.pdf")

    with open_session(source) as session:
        description = session.describe_image(select(session))
        assert description.refusals == {
            ImageAction.CROP: {EditabilityReason.COMPLEX_CLIP},
            ImageAction.DUPLICATE: {EditabilityReason.COMPLEX_CLIP},
        }
        change(session, by=Matrix.translation(100, -50))
        session.save_as(tmp_path / "result.pdf")

    pixels = render(tmp_path / "result.pdf")
    assert is_near(color_at(pixels, 210, 540), WHITE)
    assert is_near(color_at(pixels, 290, 500), RED)


def test_a_state_change_after_the_image_does_not_hide_its_clip(tmp_path):
    command = (
        b"q 100 400 100 200 re W n 200 0 0 200 100 400 cm /Im0 Do 0 g Q"
    )
    source = write_document(
        tmp_path / "source.pdf", picture_page(("Im0", quarters(), command))
    )

    with open_session(source) as session:
        assert placement(session).crop == Box(0, 0, 0.5, 1)
        change(session, by=Matrix.translation(200, 0))
        session.save_as(tmp_path / "result.pdf")

    pixels = render(tmp_path / "result.pdf")
    assert is_near(color_at(pixels, 310, 590), RED)
    assert is_near(color_at(pixels, 490, 590), WHITE)


@pytest.mark.parametrize(
    ("area", "is_cut"),
    [
        (b"100 400 100 200 re", True),
        (b"100 400 m 300 400 l 200 600 l h", True),
        (b"100 400 50 200 re 150 400 150 200 re", True),
        (b"0 0 595 842 re", False),
        # Tarayıcıların yuvarladığı sayfa alanı görselden kıl payı küçüktür.
        (b"100.2 400 199.6 200 re", False),
    ],
)
@pytest.mark.parametrize("is_in_form", [False, True])
def test_a_clip_shared_with_other_content_is_not_revealed(
    tmp_path, area, is_cut, is_in_form
):
    """Görselle taşınmayan kırpma: kopya ve görünen hâl gizli bölümü
    gösterirdi."""
    photo = draw("Im0", 200, 0, 0, 200, 100, 400)

    def build(pdf):
        objects = {"Im0": image_object(pdf, quarters())}
        drawing = photo

        if is_in_form:
            form = make_form(
                pdf,
                photo,
                Resources=Dictionary(XObject=Dictionary(**objects)),
            )
            objects, drawing = {"Fm0": form}, b"/Fm0 Do"

        add_page(
            pdf,
            b"q %s W n 0 0 5 5 re f %s Q" % (area, drawing),
            xobjects=objects,
        )

    source = write_document(tmp_path / "source.pdf", build)

    with open_session(source) as session:
        refusals = session.describe_image(select(session)).refusals
        target = tmp_path / "seen.png"

        if not is_cut:
            assert not refusals
            session.export_image(select(session), ExportMode.VISIBLE, target)
            return

        assert refusals == {
            ImageAction.DUPLICATE: {EditabilityReason.COMPLEX_CLIP}
        }

        with pytest.raises(EditRefusedError):
            session.export_image(select(session), ExportMode.VISIBLE, target)

        assert not target.exists()


@pytest.mark.parametrize("name", ["Im1", "Im2"])
@pytest.mark.parametrize("second", ["replace", "insert"])
def test_a_removed_name_is_not_given_to_another_image(tmp_path, name, second):
    """Kayıt denetimi özgün belgedeki adı aynı adlı yeni nesneyle
    karşılaştırır."""
    source = write_document(
        tmp_path / "source.pdf",
        picture_page((name, quarters(), (200, 0, 0, 200, 100, 400))),
    )

    with open_session(source) as session:
        replacement(session)

        if second == "replace":
            replacement(session, color=GREEN)
        else:
            session.insert_image(
                0,
                session.load_image(file_bytes(STRIPES)),
                ImagePlacement(Matrix(50, 0, 0, 50, 400, 200)),
            )

        session.save_as(tmp_path / "result.pdf")


@pytest.mark.parametrize("name", ["Fm1", "Fm2"])
def test_a_removed_form_name_is_not_reused(tmp_path, name):
    def build(pdf):
        form = make_form(
            pdf,
            draw("Im0", 200, 0, 0, 200, 100, 400) + b" 0 0 5 5 re f",
            Resources=Dictionary(
                XObject=Dictionary(Im0=image_object(pdf, quarters()))
            ),
        )
        add_page(pdf, b"/%s Do" % name.encode(), xobjects={name: form})

    source = write_document(tmp_path / "source.pdf", build)

    with open_session(source) as session:
        for _ in range(3):
            change(session, by=Matrix.translation(10, 0))

        session.save_as(tmp_path / "result.pdf")


def test_a_clip_that_also_frames_text_stays(tmp_path):
    """Kırpma yolunun içinde metin de var: görsel taşınınca metin aynı
    yerde ve aynı kırpmayla kalır."""

    def build(pdf):
        font = EmbeddedFont(pdf, TURKISH_LETTERS)
        add_page(
            pdf,
            b"q 50 350 400 300 re W n BT /F1 14 Tf 60 620 Td "
            + font.show("Çerçeve içi")
            + b" ET "
            + draw("Im0", 100, 0, 0, 100, 100, 400)
            + b" Q",
            xobjects={"Im0": image_object(pdf, quarters())},
            F1=font.object,
        )

    source = write_document(tmp_path / "source.pdf", build)

    with open_session(source) as session:
        change(session, by=Matrix.translation(150, 50))
        assert page_text(session) == "Çerçeve içi"
        session.save_as(tmp_path / "result.pdf")

    left, bottom, right, top = changed_box(
        render(source), render(tmp_path / "result.pdf")
    )
    assert left >= 99 and bottom >= 399 and right <= 351 and top <= 551


def test_a_soft_mask_state_allows_deleting_and_the_original(tmp_path):
    def build(pdf):
        group = make_form(
            pdf,
            b"1 g 0 0 595 842 re f",
            Group=Dictionary(S=Name.Transparency, CS=Name.DeviceGray),
        )
        page = add_page(
            pdf,
            b"q /GS gs 100 0 0 100 100 400 cm /Im0 Do Q",
            xobjects={"Im0": image_object(pdf, quarters())},
        )
        page.Resources.ExtGState = Dictionary(
            GS=Dictionary(
                SMask=Dictionary(S=Name.Luminosity, G=pdf.make_indirect(group))
            )
        )

    source = write_document(tmp_path / "source.pdf", build)

    with open_session(source) as session:
        description = session.describe_image(select(session))
        assert not description.allows(ImageAction.TRANSFORM)
        assert not description.allows(ImageAction.REPLACE)
        assert description.allows(ImageAction.DELETE)

        with pytest.raises(EditRefusedError) as refused:
            change(session, by=Matrix.translation(50, 0))

        assert refused.value.reasons == {EditabilityReason.SOFT_MASK_STATE}

        # Maskenin gizlediği kısım "göründüğü gibi" diye kaydedilmez.
        with pytest.raises(EditRefusedError) as refused:
            session.export_image(
                select(session), ExportMode.VISIBLE, tmp_path / "seen.png"
            )

        assert refused.value.reasons == {EditabilityReason.SOFT_MASK_STATE}
        session.export_image(
            select(session), ExportMode.ORIGINAL, tmp_path / "original.png"
        )
        session.change_image(select(session), None)
        session.save_as(tmp_path / "result.pdf")


def test_an_image_on_a_hidden_layer_is_not_touched(tmp_path):
    def build(pdf):
        layer = pdf.make_indirect(Dictionary(Type=Name.OCG, Name="Gizli"))
        page = add_page(
            pdf,
            b"/OC /L0 BDC q 100 0 0 100 100 400 cm /Im0 Do Q EMC "
            + draw("Im0", 100, 0, 0, 100, 300, 400),
            xobjects={"Im0": image_object(pdf, quarters())},
        )
        page.Resources.Properties = Dictionary(L0=layer)
        pdf.Root.OCProperties = Dictionary(
            OCGs=Array([layer]), D=Dictionary(OFF=Array([layer]))
        )

    source = write_document(tmp_path / "source.pdf", build)

    with open_session(source) as session:
        hidden = session.describe_image(select(session))
        assert set(hidden.refusals) == set(ImageAction)

        with pytest.raises(EditRefusedError):
            session.change_image(select(session), None)

        change(session, 1, by=Matrix.translation(0, 50))
        session.save_as(tmp_path / "result.pdf")


def test_resources_inherited_from_the_page_tree(tmp_path):
    source = tmp_path / "source.pdf"

    with pikepdf.new() as pdf:
        for _ in range(2):
            add_page(pdf, draw("Im0", 100, 0, 0, 100, 100, 400))

        pdf.Root.Pages.Resources = Dictionary(
            XObject=Dictionary({"/Im0": image_object(pdf, quarters())})
        )

        for page in pdf.pages:
            del page.obj.Resources

        pdf.save(source)

    with open_session(source) as session:
        replacement(session)
        session.save_as(tmp_path / "result.pdf")

    result = tmp_path / "result.pdf"
    assert is_near(color_at(render(result), 110, 490), BLUE)
    assert is_near(color_at(render(result, 1), 110, 490), RED)


def test_excess_restores_and_open_states(tmp_path):
    """Artan `Q` ve kapanmamış `q` görselin yerini veya ekleneni bozmaz."""

    def build(pdf):
        add_page(
            pdf,
            draw("Im0", 100, 0, 0, 100, 100, 400)
            + b" Q Q 0.5 0 0 0.5 20 20 cm 1 0 0 rg",
            xobjects={"Im0": image_object(pdf, quarters())},
        )

    source = write_document(tmp_path / "source.pdf", build)

    with open_session(source) as session:
        session.insert_image(
            0,
            session.load_image(file_bytes(STRIPES)),
            ImagePlacement(Matrix(100, 0, 0, 100, 300, 400)),
        )
        change(session, by=Matrix.translation(0, 150))
        session.save_as(tmp_path / "result.pdf")

    pixels = render(tmp_path / "result.pdf")
    assert is_near(color_at(pixels, 350, 450), GREEN)
    assert is_near(color_at(pixels, 110, 640), RED)


@pytest.mark.parametrize("mode", ["indexed", "icc", "cmyk", "gray", "two"])
def test_color_spaces(tmp_path, mode):
    def build(pdf):
        if mode == "indexed":
            picture = quarters().quantize(8, dither=Image.Dither.NONE)
            item = image_object(pdf, Image.frombytes(
                "L", picture.size, picture.tobytes()
            ))
            item.ColorSpace = Array(
                [
                    Name.Indexed,
                    Name.DeviceRGB,
                    7,
                    pikepdf.String(
                        bytes(picture.getpalette()[:24]).ljust(24, b"\0")
                    ),
                ]
            )
        elif mode == "icc":
            from PIL import ImageCms

            item = image_object(pdf, quarters())
            profile = ImageCms.ImageCmsProfile(
                ImageCms.createProfile("sRGB")
            ).tobytes()
            item.ColorSpace = Array(
                [Name.ICCBased, pdf.make_stream(profile, N=3)]
            )
        elif mode == "two":
            item = image_object(pdf, Image.new("L", (40, 40)))
            item.BitsPerComponent = 1
            item.write(np.packbits(np.eye(40, dtype=bool), axis=1).tobytes())
        else:
            item = image_object(
                pdf, quarters().convert("CMYK" if mode == "cmyk" else "L")
            )

        picture_page(("Im0", item, (100, 0, 0, 100, 100, 400)))(pdf)

    source = write_document(tmp_path / "source.pdf", build)
    result = tmp_path / "result.pdf"

    with open_session(source) as session:
        assert not session.describe_image(select(session)).refusals
        change(session, by=Matrix.translation(150, 100))
        session.save_as(result)

    # Görselin verisi yeniden kodlanmaz.
    assert image_data(source) == image_data(result)
    old, new = render(source), render(result)
    assert np.allclose(old[342:442, 100:200], new[242:342, 250:350], atol=2)
