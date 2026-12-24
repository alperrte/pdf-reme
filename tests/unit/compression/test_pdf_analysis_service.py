from io import BytesIO

import pikepdf
import pytest
from pikepdf import (
    Dictionary,
    Name,
    Pdf,
    Stream,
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
from pdf_reme.infrastructure.pdf.pdf_analysis_service import (
    PdfAnalysisService,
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

    assert image.page_numbers == (1, 2)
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

def test_matrix_multiplication_preserves_nested_scaling():
    service = PdfAnalysisService()

    first = (
        2.0,
        0.0,
        0.0,
        2.0,
        0.0,
        0.0,
    )

    second = (
        100.0,
        0.0,
        0.0,
        75.0,
        10.0,
        20.0,
    )

    result = service._multiply_matrices(
        first,
        second,
    )

    assert result[0] == pytest.approx(200.0)
    assert result[3] == pytest.approx(150.0)

    assert result[4] == pytest.approx(20.0)
    assert result[5] == pytest.approx(40.0)


GUARDED_WIDTH = 1200
CONTROL_WIDTH = 1000
SMALL_DRAW = b"q 150 0 0 100 0 0 cm /Im1 Do Q"


def _image(pdf, width=GUARDED_WIDTH):
    image = pdf.make_stream(b"x")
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


def _actions(path, pdf):
    pdf.save(path)

    analysis = PdfAnalysisService().analyze(path)
    plan = AdaptiveCompressionPlanner().create_plan(
        analysis,
        get_preset_options(CompressionProfile.BALANCED),
    )
    widths = {
        image.object_id: image.width_px
        for image in analysis.images
    }

    return {
        widths[image.object_id]: image.action
        for image in plan.images
    }


PROTECTED = {
    GUARDED_WIDTH: ImageCompressionAction.KEEP,
    CONTROL_WIDTH: ImageCompressionAction.DOWNSAMPLE,
}


def _add_control_page(pdf):
    _page(
        pdf,
        SMALL_DRAW,
        XObject=Dictionary(Im1=_image(pdf, CONTROL_WIDTH)),
    )


def _form_usage(pdf, image):
    return {"XObject": Dictionary(Fm=_large_form(pdf, image))}


def _nested_cyclic_form_usage(pdf, image):
    outer = _form(pdf, b"/Fm Do")
    inner = _large_form(pdf, image)
    inner.Resources.XObject.Fm = outer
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
        _form_usage,
        _nested_cyclic_form_usage,
        _pattern_usage,
        _soft_mask_usage,
        _type3_usage,
    ],
)
@pytest.mark.parametrize("same_page", [True, False])
def test_nested_image_usage_is_kept(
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
        _page(pdf, SMALL_DRAW, **resources)
    else:
        _page(pdf, SMALL_DRAW, XObject=direct)
        _page(pdf, b"q Q", **resources)

    _add_control_page(pdf)

    assert _actions(tmp_path / "nested.pdf", pdf) == PROTECTED


@pytest.mark.parametrize("state_key", [False, True])
def test_annotation_appearance_image_is_kept(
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

    assert _actions(tmp_path / "annotation.pdf", pdf) == PROTECTED


def test_form_without_resources_keeps_page_images(tmp_path):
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

    assert _actions(tmp_path / "inherit.pdf", pdf) == PROTECTED


def test_user_unit_page_images_are_kept(tmp_path):
    pdf = Pdf.new()
    image = _image(pdf)
    _page(pdf, SMALL_DRAW, XObject=Dictionary(Im1=image))
    page = _page(pdf, SMALL_DRAW, XObject=Dictionary(Im1=image))
    page.obj.UserUnit = 4
    _add_control_page(pdf)

    assert _actions(tmp_path / "user_unit.pdf", pdf) == PROTECTED


@pytest.mark.parametrize(
    "content",
    [
        b"q ] /Im1 Do Q",
        b"q 1 0 0 cm /Im1 Do Q",
    ],
    ids=["broken_syntax", "short_matrix"],
)
def test_unreadable_page_keeps_all_images(
    tmp_path,
    content,
):
    pdf = Pdf.new()
    _page(pdf, SMALL_DRAW, XObject=Dictionary(Im1=_image(pdf)))
    _add_control_page(pdf)
    _page(pdf, content)

    assert set(
        _actions(tmp_path / "unreadable.pdf", pdf).values()
    ) == {ImageCompressionAction.KEEP}


def test_undecodable_content_keeps_all_images(tmp_path):
    pdf = Pdf.new()
    _add_control_page(pdf)
    page = _page(pdf, b"")
    page.obj.Contents.write(b"bozuk", filter=Name.FlateDecode)

    assert _actions(tmp_path / "undecodable.pdf", pdf) == {
        CONTROL_WIDTH: ImageCompressionAction.KEEP
    }


def test_blank_page_does_not_disable_compression(tmp_path):
    pdf = Pdf.new()
    _add_control_page(pdf)
    pdf.add_blank_page()

    assert _actions(tmp_path / "blank.pdf", pdf) == {
        CONTROL_WIDTH: ImageCompressionAction.DOWNSAMPLE
    }


def test_earlier_usage_of_later_discovered_image_is_measured(
    tmp_path,
):
    pdf = Pdf.new()
    image = _image(pdf)
    # Aynı kaynak adı, ilk sayfada görseli get_images'tan gizleyebilir.
    form = _large_form(pdf, _image(pdf, CONTROL_WIDTH))
    _page(
        pdf,
        b"q 600 0 0 400 0 0 cm /Im1 Do Q /Fm Do",
        XObject=Dictionary(Im1=image, Fm=form),
    )
    _page(pdf, SMALL_DRAW, XObject=Dictionary(Im1=image))

    actions = _actions(tmp_path / "hidden.pdf", pdf)

    assert actions[GUARDED_WIDTH] == ImageCompressionAction.KEEP
