import logging
import random
import zlib
from io import BytesIO

import pikepdf
import pytest
from pikepdf import (
    Array,
    Dictionary,
    Name,
    Pdf,
    Stream,
    String,
)
from PIL import Image

from pdf_reme.application.compression.options import (
    CompressionProfile,
)
from pdf_reme.application.compression.plan import (
    ImageCompressionAction,
)
from pdf_reme.application.compression.planner import (
    AdaptiveCompressionPlanner,
)
from pdf_reme.application.compression.presets import (
    get_preset_options,
)
from pdf_reme.application.pdf_analysis import (
    UnsupportedImageReason,
)
from pdf_reme.infrastructure.pdf.pdf_analysis_service import (
    PdfAnalysisService,
)
from pdf_reme.infrastructure.pdf.pdf_structure_compression_engine import (
    PdfStructureCompressionEngine,
)


def _create_test_pdf(path):
    pdf = Pdf.new()

    image = Image.new(
        "RGB",
        (400, 300),
        (120, 150, 180),
    )

    buffer = BytesIO()

    image.save(
        buffer,
        format="JPEG",
        quality=90,
    )

    image_stream = Stream(
        pdf,
        buffer.getvalue(),
    )

    image_stream.Type = Name.XObject
    image_stream.Subtype = Name.Image
    image_stream.Width = 400
    image_stream.Height = 300
    image_stream.ColorSpace = Name.DeviceRGB
    image_stream.BitsPerComponent = 8
    image_stream.Filter = Name.DCTDecode

    image_ref = pdf.make_indirect(
        image_stream
    )

    font = pdf.make_indirect(
        Dictionary(
            Type=Name.Font,
            Subtype=Name.Type1,
            BaseFont=Name.Helvetica,
        )
    )

    # Page 1:
    # text + aynı image
    resources_1 = Dictionary(
        XObject=Dictionary(),
        Font=Dictionary(),
    )

    resources_1.XObject[
        Name("/Im1")
    ] = image_ref

    resources_1.Font[
        Name("/F1")
    ] = font

    page_1 = Dictionary(
        Type=Name.Page,
        MediaBox=[0, 0, 600, 800],
        Resources=resources_1,
        Contents=pdf.make_stream(
            b"BT /F1 12 Tf "
            b"40 700 Td "
            b"(PDF-REME) Tj ET "
            b"q 200 0 0 150 "
            b"20 400 cm /Im1 Do Q"
        ),
    )

    pdf.pages.append(
        pikepdf.Page(page_1)
    )

    # Page 2:
    # vector + aynı image
    resources_2 = Dictionary(
        XObject=Dictionary(),
    )

    resources_2.XObject[
        Name("/Im1")
    ] = image_ref

    page_2 = Dictionary(
        Type=Name.Page,
        MediaBox=[0, 0, 600, 800],
        Resources=resources_2,
        Contents=pdf.make_stream(
            b"10 10 100 100 re S "
            b"q 150 0 0 112.5 "
            b"20 300 cm /Im1 Do Q"
        ),
    )

    pdf.pages.append(
        pikepdf.Page(page_2)
    )

    pdf.save(path)

    buffer.close()
    image.close()

    return path


def test_analyzer_reads_basic_pdf_information(
    tmp_path,
):
    source = _create_test_pdf(
        tmp_path / "analysis.pdf"
    )

    result = PdfAnalysisService().analyze(
        source
    )

    assert result.source_path == source
    assert result.file_size_bytes > 0
    assert result.page_count == 2

    assert result.text_page_count == 1
    assert result.vector_page_count == 1

    assert result.contains_text is True
    assert result.contains_vector_graphics is True


def test_shared_image_is_counted_once(
    tmp_path,
):
    source = _create_test_pdf(
        tmp_path / "shared.pdf"
    )

    result = PdfAnalysisService().analyze(
        source
    )

    assert result.image_count == 1

    image = result.images[0]

    assert image.width_px == 400
    assert image.height_px == 300

    assert image.stream_size_bytes > 0

    assert image.filters == (
        "/DCTDecode",
    )

    assert (
        image.color_space
        == "/DeviceRGB"
    )

    assert image.bits_per_component == 8

    assert image.has_smask is False
    assert image.has_mask is False
    assert image.is_image_mask is False


def test_image_stream_bytes_are_not_double_counted(
    tmp_path,
):
    source = _create_test_pdf(
        tmp_path / "streams.pdf"
    )

    result = PdfAnalysisService().analyze(
        source
    )

    assert result.image_count == 1

    assert (
        result.total_image_stream_bytes
        == result.images[0].stream_size_bytes
    )


def test_missing_pdf_is_rejected(
    tmp_path,
):
    with pytest.raises(
        FileNotFoundError
    ):
        PdfAnalysisService().analyze(
            tmp_path / "missing.pdf"
        )


def test_non_pdf_is_rejected(
    tmp_path,
):
    source = tmp_path / "test.txt"
    source.write_text("hello")

    with pytest.raises(
        ValueError,
        match="Yalnızca PDF",
    ):
        PdfAnalysisService().analyze(
            source
        )


def test_effective_dpi_uses_largest_display_size(
    tmp_path,
):
    source = _create_test_pdf(
        tmp_path / "dpi.pdf"
    )

    result = PdfAnalysisService().analyze(
        source
    )

    image = result.images[0]

    assert image.max_display_width_points == pytest.approx(
        200.0
    )

    assert image.max_display_height_points == pytest.approx(
        150.0
    )

    assert image.effective_dpi_x == pytest.approx(
        144.0
    )

    assert image.effective_dpi_y == pytest.approx(
        144.0
    )

GUARDED_WIDTH = 1200
CONTROL_WIDTH = 1000
SMALL_DRAW = b"q 150 0 0 100 0 0 cm /Im1 Do Q"
SMALL_SIZE = (150, 100)
LARGE_SIZE = (600, 400)


def _image(pdf, width=GUARDED_WIDTH):
    buffer = BytesIO()
    # Planner yalnızca güvenle işlenebilen JPEG'i küçültür.
    Image.new("RGB", (width, 800)).save(buffer, format="JPEG")
    image = pdf.make_stream(buffer.getvalue())
    image.Filter = Name.DCTDecode
    image.Type = Name.XObject
    image.Subtype = Name.Image
    image.Width = width
    image.Height = 800
    image.ColorSpace = Name.DeviceRGB
    image.BitsPerComponent = 8

    return image


def _form(pdf, content=b"", resources=None):
    form = pdf.make_stream(content)
    form.Type = Name.XObject
    form.Subtype = Name.Form
    form.BBox = [0, 0, 600, 800]

    if resources is not None:
        form.Resources = resources

    return form


def _page(pdf, content, **resources):
    pdf.pages.append(
        pikepdf.Page(
            Dictionary(
                Type=Name.Page,
                MediaBox=[0, 0, 600, 800],
                Resources=Dictionary(**resources),
                Contents=pdf.make_stream(content),
            )
        )
    )

    return pdf.pages[-1]


def _large_form(pdf, image):
    return _form(
        pdf,
        b"q 600 0 0 400 0 0 cm /Im1 Do Q",
        Dictionary(XObject=Dictionary(Im1=image)),
    )


def _sizes(path, pdf):
    pdf.save(path)

    return _measured_sizes(path)


def _measured_sizes(path):
    """Görselin sayfadaki en büyük boyutu; bilinemiyorsa None."""
    analysis = PdfAnalysisService().analyze(path)
    plan = AdaptiveCompressionPlanner().create_plan(
        analysis,
        get_preset_options(CompressionProfile.STRONG),
    )
    sizes = {}

    for image, planned in zip(analysis.images, plan.images, strict=True):
        if image.max_display_width_points is None:
            # Boyutu bilinmeyen görselin çözünürlüğü düşürülmez.
            assert planned.action != ImageCompressionAction.DOWNSAMPLE
            sizes[image.width_px] = None
        else:
            sizes[image.width_px] = (
                pytest.approx(image.max_display_width_points),
                pytest.approx(image.max_display_height_points),
            )

    return sizes


def _add_control_page(pdf):
    _page(
        pdf,
        SMALL_DRAW,
        XObject=Dictionary(Im1=_image(pdf, CONTROL_WIDTH)),
    )


def _nested_cyclic_form_usage(pdf, image):
    outer = _form(pdf, b"/Fm Do")
    inner = _form(
        pdf,
        b"q 600 0 0 400 0 0 cm /Im1 Do Q /Fm Do",
        Dictionary(XObject=Dictionary(Im1=image, Fm=outer)),
    )
    outer.Resources = Dictionary(XObject=Dictionary(Fm=inner))

    return {"XObject": Dictionary(Fm=outer)}


def _pattern_usage(pdf, image):
    pattern = _large_form(pdf, image)
    pattern.PatternType = 1

    return {"Pattern": Dictionary(P1=pattern)}


def _soft_mask_usage(pdf, image):
    state = Dictionary(
        SMask=Dictionary(
            S=Name.Luminosity,
            G=_large_form(pdf, image),
        )
    )

    return {"ExtGState": Dictionary(GS1=state)}


def _type3_usage(pdf, image):
    font = Dictionary(
        Type=Name.Font,
        Subtype=Name.Type3,
        Resources=Dictionary(XObject=Dictionary(Im1=image)),
    )

    return {"Font": Dictionary(F1=font)}


@pytest.mark.parametrize(
    "usage",
    [
        _nested_cyclic_form_usage,
        _pattern_usage,
        _soft_mask_usage,
        _type3_usage,
    ],
)
@pytest.mark.parametrize("same_page", [True, False])
def test_image_with_unknown_usage_is_not_measured(
    tmp_path,
    usage,
    same_page,
):
    pdf = Pdf.new()
    image = _image(pdf)
    direct = Dictionary(Im1=image)
    resources = usage(pdf, image)

    if same_page:
        xobjects = resources.get("XObject", Dictionary())
        xobjects.Im1 = image
        resources["XObject"] = xobjects
        _page(pdf, SMALL_DRAW + b" /Fm Do", **resources)
    else:
        _page(pdf, SMALL_DRAW, XObject=direct)
        _page(pdf, b"/Fm Do", **resources)

    _add_control_page(pdf)

    assert _sizes(tmp_path / "nested.pdf", pdf) == {
        GUARDED_WIDTH: None,
        CONTROL_WIDTH: SMALL_SIZE,
    }


def test_form_images_are_measured_through_every_matrix(tmp_path):
    pdf = Pdf.new()
    inner = _large_form(pdf, _image(pdf))
    inner.Matrix = [0, 0.5, -0.5, 0, 30, 40]
    outer = _form(
        pdf,
        b"q 2 0 0 2 0 0 cm /Fm Do Q 0.1 0 0 0.1 0 0 cm /Fm Do",
        Dictionary(XObject=Dictionary(Fm=inner)),
    )
    _page(
        pdf,
        b"q 0.25 0 0 0.25 0 0 cm /Fm Do Q",
        XObject=Dictionary(Fm=outer),
    )

    # 600 x 400 punto, 0,5 (form) x 2 (dış form) x 0,25 (sayfa).
    assert _sizes(tmp_path / "form.pdf", pdf) == {
        GUARDED_WIDTH: (150, 100)
    }


def test_repeated_nested_forms_are_measured_once(tmp_path):
    """Her düzey bir alttakini 10 kez çizer: açılsa 10^15 çizim."""
    pdf = Pdf.new()
    form = _large_form(pdf, _image(pdf))

    for _ in range(15):
        form = _form(
            pdf,
            b"/Fm Do " * 10,
            Dictionary(XObject=Dictionary(Fm=form)),
        )

    _page(pdf, b"/Fm Do", XObject=Dictionary(Fm=form))

    assert _sizes(tmp_path / "bomb.pdf", pdf) == {GUARDED_WIDTH: LARGE_SIZE}


@pytest.mark.parametrize("state_key", [False, True])
def test_annotation_appearance_image_is_not_measured(
    tmp_path,
    state_key,
):
    pdf = Pdf.new()
    image = _image(pdf)
    page = _page(pdf, SMALL_DRAW, XObject=Dictionary(Im1=image))
    appearance = _large_form(pdf, image)

    if state_key:
        appearance = Dictionary(On=appearance)

    page.obj.Annots = [
        Dictionary(
            Type=Name.Annot,
            Subtype=Name.Stamp,
            Rect=[0, 0, 600, 400],
            AP=Dictionary(N=appearance),
        )
    ]
    _add_control_page(pdf)

    assert _sizes(tmp_path / "annotation.pdf", pdf) == {
        GUARDED_WIDTH: None,
        CONTROL_WIDTH: SMALL_SIZE,
    }


def test_form_without_resources_hides_page_images(tmp_path):
    pdf = Pdf.new()
    _page(
        pdf,
        SMALL_DRAW + b" /Fm Do",
        XObject=Dictionary(
            Im1=_image(pdf),
            Fm=_form(pdf, b"q 600 0 0 400 0 0 cm /Im1 Do Q"),
        ),
    )
    _add_control_page(pdf)

    assert _sizes(tmp_path / "inherit.pdf", pdf) == {
        GUARDED_WIDTH: None,
        CONTROL_WIDTH: SMALL_SIZE,
    }


def test_cycle_through_unidentified_resources_ends(tmp_path):
    """Type3 font ve kaynakları doğrudan nesne; döngü yalnızca ortak
    font sözlüğünden geçer."""
    pdf = Pdf.new()
    fonts = pdf.make_indirect(Dictionary())
    fonts.F1 = Dictionary(
        Type=Name.Font,
        Subtype=Name.Type3,
        Resources=Dictionary(Font=fonts),
    )
    _page(pdf, b"q Q", Font=fonts)
    _add_control_page(pdf)

    assert _sizes(tmp_path / "cycle.pdf", pdf) == {CONTROL_WIDTH: None}


def test_user_unit_scales_the_display_size(tmp_path):
    pdf = Pdf.new()
    image = _image(pdf)
    _page(pdf, SMALL_DRAW, XObject=Dictionary(Im1=image))
    page = _page(pdf, SMALL_DRAW, XObject=Dictionary(Im1=image))
    page.obj.UserUnit = 4

    assert _sizes(tmp_path / "user_unit.pdf", pdf) == {
        GUARDED_WIDTH: LARGE_SIZE
    }


@pytest.mark.parametrize(
    "content",
    [
        b"q ] /Im1 Do Q",
        b"q 1 0 0 cm /Im1 Do Q",
    ],
    ids=["broken_syntax", "short_matrix"],
)
def test_unreadable_page_hides_only_its_images(
    tmp_path,
    content,
):
    pdf = Pdf.new()
    image = _image(pdf)
    _page(pdf, SMALL_DRAW, XObject=Dictionary(Im1=image))
    _add_control_page(pdf)
    _page(pdf, content, XObject=Dictionary(Im1=image))

    assert _sizes(tmp_path / "unreadable.pdf", pdf) == {
        GUARDED_WIDTH: None,
        CONTROL_WIDTH: SMALL_SIZE,
    }


def test_undecodable_content_hides_its_images(tmp_path):
    pdf = Pdf.new()
    image = _image(pdf)
    _page(pdf, SMALL_DRAW, XObject=Dictionary(Im1=image))
    page = _page(pdf, b"", XObject=Dictionary(Im1=image))
    page.obj.Contents.write(b"bozuk", filter=Name.FlateDecode)

    assert _sizes(tmp_path / "undecodable.pdf", pdf) == {GUARDED_WIDTH: None}


def test_page_without_images_does_not_disable_compression(tmp_path):
    pdf = Pdf.new()
    _add_control_page(pdf)
    pdf.add_blank_page()
    _page(pdf, b"/Im1 Do", XObject=Name.Bozuk)

    assert _sizes(tmp_path / "blank.pdf", pdf) == {CONTROL_WIDTH: SMALL_SIZE}


def test_same_resource_name_in_form_and_page_is_not_mixed(tmp_path):
    pdf = Pdf.new()
    image = _image(pdf)
    form = _large_form(pdf, _image(pdf, CONTROL_WIDTH))
    _page(
        pdf,
        b"q 300 0 0 200 0 0 cm /Im1 Do Q /Fm Do",
        XObject=Dictionary(Im1=image, Fm=form),
    )
    _page(pdf, SMALL_DRAW, XObject=Dictionary(Im1=image))

    assert _sizes(tmp_path / "names.pdf", pdf) == {
        GUARDED_WIDTH: (300, 200),
        CONTROL_WIDTH: LARGE_SIZE,
    }


def _save_patched(pdf, path, old, new):
    """UTF-8 olmayan ad, kaydedilen PDF'te aynı uzunlukta
    bayt değiştirilerek yazılır."""
    pdf.save(path, compress_streams=False, static_id=True)
    path.write_bytes(path.read_bytes().replace(old, new))

    return path


def _assert_read_error_logged(caplog, path, context, error_name):
    assert context in caplog.text
    assert error_name in caplog.text
    assert path.parent.name not in caplog.text


def _non_utf8_image_name(pdf):
    _page(
        pdf,
        b"q 150 0 0 100 0 0 cm /Gxxxrsel Do Q",
        XObject=Dictionary(Gxxxrsel=_image(pdf)),
    )


def _broken_annotation(pdf):
    page = _page(pdf, b"q Q")
    page.obj.Annots = Array([5])


# (sayfa, log bağlamı, hata türü, denetim görseli ölçülebilir mi). Hangi
# görselleri çizdiği anlaşılamayan sayfa bütün ölçümleri geçersiz kılar.
UNREADABLE_PAGES = {
    "image_name": (
        _non_utf8_image_name,
        "içerik akışı",
        "UnicodeDecodeError",
        True,
    ),
    "xobject_number": (
        lambda pdf: _page(pdf, b"/Im1 Do", XObject=5),
        "sayfa",
        "AttributeError",
        False,
    ),
    "form_resources": (
        lambda pdf: _page(
            pdf,
            b"/Fm Do",
            XObject=Dictionary(Fm=_form(pdf, resources=5)),
        ),
        "sayfa",
        "AttributeError",
        False,
    ),
    "annotation": (
        _broken_annotation,
        "sayfa",
        "AttributeError",
        False,
    ),
}


@pytest.mark.parametrize("case", UNREADABLE_PAGES)
def test_unreadable_pdf_object_hides_images(
    tmp_path,
    caplog,
    case,
):
    build_page, context, error_name, measurable = UNREADABLE_PAGES[case]
    pdf = Pdf.new()
    build_page(pdf)
    _add_control_page(pdf)
    path = _save_patched(
        pdf,
        tmp_path / "unreadable.pdf",
        b"/Gxxxrsel",
        b"/G#f6rsel",
    )

    with caplog.at_level(logging.WARNING):
        sizes = _measured_sizes(path)

    assert sizes.pop(CONTROL_WIDTH) == (SMALL_SIZE if measurable else None)
    assert set(sizes.values()) <= {None}
    _assert_read_error_logged(caplog, path, context, error_name)


INDEXED_SPACE = Array(
    [Name.Indexed, Name.DeviceRGB, 0, String(b"abc")]
)


@pytest.mark.parametrize(
    ("key", "value", "old", "new", "field", "unknown", "context"),
    [
        (
            "/ColorSpace",
            Name.DeviceRGB,
            b"/DeviceRGB",
            b"/Device#f6",
            "color_space",
            None,
            "renk uzayı",
        ),
        (
            "/ColorSpace",
            INDEXED_SPACE,
            b"/DeviceRGB",
            b"/Device#f6",
            "color_space",
            None,
            "renk uzayı",
        ),
        (
            "/Filter",
            Name.DCTDecode,
            b"/DCTDecode",
            b"/DCT#f6ode",
            "filters",
            (),
            "filtre adı",
        ),
        (
            "/Filter",
            Array([Name.DCTDecode]),
            b"/DCTDecode",
            b"/DCT#f6ode",
            "filters",
            (),
            "filtre adı",
        ),
    ],
    ids=["color_name", "color_array", "filter_name", "filter_array"],
)
def test_non_utf8_image_value_is_unknown(
    tmp_path,
    caplog,
    key,
    value,
    old,
    new,
    field,
    unknown,
    context,
):
    pdf = Pdf.new()
    image = _image(pdf)
    image[key] = value
    _page(pdf, SMALL_DRAW, XObject=Dictionary(Im1=image))
    path = _save_patched(pdf, tmp_path / "value.pdf", old, new)

    with caplog.at_level(logging.WARNING):
        result = PdfAnalysisService().analyze(path)

    assert getattr(result.images[0], field) == unknown
    _assert_read_error_logged(
        caplog,
        path,
        context,
        "UnicodeDecodeError",
    )


def test_content_before_unreadable_name_is_counted(
    tmp_path,
    caplog,
):
    pdf = Pdf.new()
    _page(pdf, b"0 0 1 1 re S /G#f6rsel Do BT (a) Tj ET")
    path = tmp_path / "partial.pdf"
    pdf.save(path)

    with caplog.at_level(logging.WARNING):
        result = PdfAnalysisService().analyze(path)

    assert result.vector_page_count == 1
    assert result.text_page_count == 0
    _assert_read_error_logged(
        caplog,
        path,
        "içerik akışı",
        "UnicodeDecodeError",
    )


def test_analyzer_reports_image_support_and_quality(tmp_path):
    pdf = Pdf.new()
    supported = _image(pdf)
    broken = pdf.make_indirect(Stream(pdf, b"bozuk"))

    for key, value in supported.items():
        if key != "/Length":
            broken[key] = value

    _page(
        pdf,
        b"q 1 0 0 1 0 0 cm /Good Do /Bad Do Q",
        XObject=Dictionary(Good=supported, Bad=broken),
    )
    path = tmp_path / "support.pdf"
    pdf.save(path)

    good, bad = sorted(
        PdfAnalysisService().analyze(path).images,
        key=lambda image: image.unsupported_reason is not None,
    )

    assert good.unsupported_reason is None
    assert good.jpeg_quality is not None
    assert bad.unsupported_reason == UnsupportedImageReason.UNREADABLE
    assert bad.jpeg_quality is None
    assert bad.stream_size_bytes == len(b"bozuk")


def _saved_size(path, output):
    """Motorun görselsiz belgeyi kaydettiği boyut."""
    analysis = PdfAnalysisService().analyze(path)
    plan = AdaptiveCompressionPlanner().create_plan(
        analysis, get_preset_options(CompressionProfile.BALANCED)
    )
    PdfStructureCompressionEngine().apply(path, output, plan)

    return output.stat().st_size


@pytest.mark.parametrize("version", ["1.4", "1.7"])
def test_analyzer_measures_the_saved_size_of_the_rest(tmp_path, version):
    randomizer = random.Random(3)
    pdf = Pdf.new()

    for index in range(150):
        _page(pdf, b"%d 0 m 10 10 l S " % index * 100)
        pdf.pages[-1].obj.Note = String(randomizer.randbytes(30).hex())

    # Belgenin XMP verisi kayıtta açık bırakılır.
    metadata = pdf.make_stream(b"<x/>" * 5000)
    metadata.Type = Name.Metadata
    metadata.Subtype = Name.XML
    pdf.Root.Metadata = metadata
    font_file = random.Random(1).randbytes(20_000)
    # Aynı font dosyası iki kez gömülü; motor birini yazar.
    pdf.Root.Fonts = Array(
        [pdf.make_stream(font_file), pdf.make_stream(font_file)]
    )
    path = tmp_path / "streams.pdf"
    pdf.save(
        path,
        compress_streams=False,
        fix_metadata_version=False,
        force_version=version,
        object_stream_mode=pikepdf.ObjectStreamMode.disable,
    )

    result = PdfAnalysisService().analyze(path)

    assert result.other_bytes < result.file_size_bytes / 2
    assert result.other_bytes == pytest.approx(
        _saved_size(path, tmp_path / "saved.pdf"), rel=0.02
    )


def test_analyzer_skips_size_measurements_when_not_needed(tmp_path):
    path = tmp_path / "image.pdf"
    pdf = Pdf.new()
    image = _noise_image(pdf, 1)
    _page(pdf, b"q 72 0 0 72 0 0 cm /A Do Q", XObject=Dictionary(A=image))
    pdf.save(path)

    measured = PdfAnalysisService().analyze(path)
    plain = PdfAnalysisService().analyze(path, measure_sizes=False)

    assert measured.other_bytes is not None
    assert measured.images[0].sample is not None
    assert plain.other_bytes is None
    assert plain.images[0].sample is None
    assert plain.images[0].effective_dpi_x == measured.images[0].effective_dpi_x


def test_analyzer_merges_duplicate_and_measures_open_images(tmp_path):
    path = tmp_path / "images.pdf"
    pdf = Pdf.new()
    first, second = (_noise_image(pdf, 1) for _ in range(2))
    blank = _noise_image(pdf, 2)
    blank.write(bytes(300 * 300 * 3))
    _page(
        pdf,
        b"q 72 0 0 72 0 0 cm /A Do /B Do /C Do Q",
        XObject=Dictionary(A=first, B=second, C=blank),
    )
    pdf.save(path, compress_streams=False)

    images = PdfAnalysisService().analyze(path).images
    # Kopyalar tek görseldir, açık veri kayıtta sıkışır.
    [kept] = [image for image in images if image.kept_size_bytes is None]
    [opened] = [image for image in images if image is not kept]

    assert kept.stream_size_bytes == len(first.read_raw_bytes())
    assert 0 < opened.kept_size_bytes < 1000


def test_duplicate_image_is_measured_at_its_largest_size(tmp_path):
    path = tmp_path / "images.pdf"
    pdf = Pdf.new()
    small, large = (_noise_image(pdf, 1) for _ in range(2))
    _page(
        pdf,
        b"q 72 0 0 72 0 0 cm /A Do Q q 144 0 0 144 0 0 cm /B Do Q",
        XObject=Dictionary(A=small, B=large),
    )
    pdf.save(path)

    [image] = PdfAnalysisService().analyze(path).images

    assert image.max_display_width_points == pytest.approx(144)
    assert image.effective_dpi_x == pytest.approx(150)


def test_analyzer_ignores_unreferenced_streams(tmp_path):
    pdf = Pdf.new()
    _page(pdf, b"")
    orphan = pdf.make_stream(b"x" * 500)
    pdf.Root.Orphan = orphan
    path = tmp_path / "orphan.pdf"
    pdf.save(path, compress_streams=False)
    data = path.read_bytes()
    # Başvuru aynı uzunlukta bir adla koparılır; xref bozulmaz.
    reference = data[data.index(b"/Orphan ") :].split(b"R", 1)[0] + b"R"
    path.write_bytes(data.replace(reference, b" " * len(reference)))

    result = PdfAnalysisService().analyze(path)

    assert result.other_bytes < result.file_size_bytes - 500


def _noise_image(pdf, seed):
    output = BytesIO()
    Image.frombytes(
        "RGB", (300, 300), random.Random(seed).randbytes(300 * 300 * 3)
    ).save(output, "JPEG", quality=80)

    return pdf.make_stream(
        output.getvalue(),
        Type=Name.XObject,
        Subtype=Name.Image,
        Width=300,
        Height=300,
        ColorSpace=Name.DeviceRGB,
        BitsPerComponent=8,
        Filter=Name.DCTDecode,
    )


def _stencil(pdf, seed, compressed=True):
    bits = random.Random(seed).randbytes(100 * 25)
    mask = pdf.make_stream(
        zlib.compress(bits, 1) if compressed else bits,
        Type=Name.XObject,
        Subtype=Name.Image,
        Width=200,
        Height=100,
        BitsPerComponent=1,
        ImageMask=True,
    )

    if compressed:
        mask.Filter = Name.FlateDecode

    return mask


@pytest.mark.parametrize("has_image", [False, True])
def test_stencil_masks_are_counted_and_never_changed(tmp_path, has_image):
    """`get_images()` maskeleri listelemez; analiz yine de saymalıdır."""
    source = tmp_path / "source.pdf"

    with Pdf.new() as pdf:
        shared = _stencil(pdf, 1)
        other = _stencil(pdf, 2, compressed=False)
        images = {"Image": _image(pdf)} if has_image else {}
        _page(
            pdf,
            b"0 g q 90 0 0 90 0 0 cm /Shared Do /Other Do Q"
            + (b" q 9 0 0 9 0 0 cm /Image Do Q" if has_image else b""),
            XObject=Dictionary(Shared=shared, Other=other, **images),
        )
        _page(pdf, b"/Shared Do", XObject=Dictionary(Shared=shared))
        pdf.save(source, compress_streams=False)
        size = sum(len(mask.read_raw_bytes()) for mask in (shared, other))

    analysis = PdfAnalysisService().analyze(source)

    assert analysis.stencil_mask_count == 2
    assert analysis.stencil_mask_bytes == size
    assert analysis.image_count == 2 + has_image

    plan = AdaptiveCompressionPlanner().create_plan(
        analysis, get_preset_options(CompressionProfile.STRONG)
    )
    output = tmp_path / "output.pdf"
    result = PdfStructureCompressionEngine().apply(source, output, plan)

    assert result.changed_image_count == has_image

    with Pdf.open(source) as before, Pdf.open(output) as after:
        for name in ("/Shared", "/Other"):
            old, new = (
                file.pages[0].Resources.XObject[name]
                for file in (before, after)
            )
            assert new.ImageMask
            assert (new.Width, new.Height) == (old.Width, old.Height)
            assert new.read_bytes() == old.read_bytes()
