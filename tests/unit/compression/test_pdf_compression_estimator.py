import random
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pikepdf
import pytest
from pikepdf import Dictionary, Name, Pdf, Stream
from PIL import Image, ImageDraw

from pdf_reme.application.compression.options import (
    CompressionProfile,
    PdfCompressionOptions,
)
from pdf_reme.application.compression.plan import (
    PdfCompressionPlan,
)
from pdf_reme.application.compression.planner import (
    AdaptiveCompressionPlanner,
)
from pdf_reme.application.compression.presets import (
    get_preset_options,
)
from pdf_reme.application.pdf_analysis import (
    PdfAnalysisResult,
    PdfImageAnalysis,
    UnsupportedImageReason,
)
from pdf_reme.infrastructure.pdf.pdf_analysis_service import (
    PdfAnalysisService,
)
from pdf_reme.infrastructure.pdf.pdf_compression_estimator import (
    PdfCompressionEstimator,
)
from pdf_reme.infrastructure.pdf.pdf_structure_compression_engine import (
    PdfStructureCompressionEngine,
)


def _options(
    *,
    min_dpi=100,
    max_dpi=200,
    quality=80,
):
    return PdfCompressionOptions(
        profile=CompressionProfile.CUSTOM,
        min_dpi=min_dpi,
        max_dpi=max_dpi,
        image_quality=quality,
    )


def _image(
    *,
    stream_size=8_000_000,
    dpi=400.0,
    filters=("/DCTDecode",),
    has_smask=False,
    has_mask=False,
    is_image_mask=False,
    jpeg_quality=None,
    unsupported_reason=None,
):
    return PdfImageAnalysis(
        object_id="10 0 R",
        page_numbers=(1,),
        width_px=2000,
        height_px=1000,
        stream_size_bytes=stream_size,
        filters=filters,
        color_space="/DeviceRGB",
        bits_per_component=8,
        has_smask=has_smask,
        has_mask=has_mask,
        is_image_mask=is_image_mask,
        max_display_width_points=360.0,
        max_display_height_points=180.0,
        effective_dpi_x=dpi,
        effective_dpi_y=dpi,
        jpeg_quality=jpeg_quality,
        unsupported_reason=unsupported_reason,
    )


def _analysis(
    image=None,
    *,
    file_size=10_000_000,
):
    images = (
        (image,)
        if image is not None
        else ()
    )

    return PdfAnalysisResult(
        source_path=Path("test.pdf"),
        file_size_bytes=file_size,
        page_count=1,
        images=images,
        text_page_count=1,
        vector_page_count=0,
    )


def _estimate(analysis, options):
    plan = AdaptiveCompressionPlanner().create_plan(
        analysis,
        options,
    )

    return PdfCompressionEstimator().estimate(
        analysis,
        plan,
    )


def test_text_only_pdf_stays_close_to_original():
    analysis = _analysis()

    estimate = _estimate(
        analysis,
        _options(),
    )

    assert (
        estimate.estimated_min_size_bytes
        == analysis.file_size_bytes
    )

    assert (
        estimate.estimated_max_size_bytes
        == analysis.file_size_bytes
    )


def test_high_dpi_image_has_large_reduction_potential():
    image = _image(
        dpi=400.0
    )

    estimate = _estimate(
        _analysis(image),
        _options(
            min_dpi=100,
            max_dpi=200,
            quality=80,
        ),
    )

    assert (
        estimate.estimated_max_size_bytes
        < 6_000_000
    )


def test_high_dpi_estimate_is_smaller_than_low_dpi():
    high_dpi = _estimate(
        _analysis(
            _image(dpi=400.0)
        ),
        _options(),
    )

    low_dpi = _estimate(
        _analysis(
            _image(dpi=150.0)
        ),
        _options(),
    )

    assert (
        high_dpi.estimated_max_size_bytes
        < low_dpi.estimated_min_size_bytes
    )


def test_lower_quality_estimates_smaller_output():
    analysis = _analysis(
        _image(dpi=400.0, jpeg_quality=95)
    )

    high_quality = _estimate(
        analysis,
        _options(
            quality=90
        ),
    )

    low_quality = _estimate(
        analysis,
        _options(
            quality=60
        ),
    )

    assert (
        low_quality.estimated_midpoint_bytes
        < high_quality.estimated_midpoint_bytes
    )


def test_missing_dpi_does_not_apply_resize():
    image = _image(
        dpi=None
    )

    estimate = _estimate(
        _analysis(image),
        _options(),
    )

    assert (
        estimate.estimated_min_size_bytes
        > 0
    )

    assert (
        estimate.estimated_max_size_bytes
        <= 10_000_000
    )


def test_masked_image_is_not_assumed_compressible():
    image = _image(
        has_mask=True
    )

    analysis = _analysis(image)

    estimate = _estimate(
        analysis,
        _options(),
    )

    assert (
        estimate.estimated_min_size_bytes
        == analysis.file_size_bytes
    )

    assert (
        estimate.estimated_max_size_bytes
        == analysis.file_size_bytes
    )


def test_smask_image_is_estimated_conservatively():
    image = _image(
        has_smask=True
    )

    analysis = _analysis(image)

    estimate = _estimate(
        analysis,
        _options(),
    )

    assert (
        estimate.estimated_min_size_bytes
        == analysis.file_size_bytes
    )

    assert (
        estimate.estimated_max_size_bytes
        == analysis.file_size_bytes
    )

def _assert_no_gain(estimate):
    assert (
        estimate.estimated_min_size_bytes
        == estimate.estimated_max_size_bytes
        == estimate.original_size_bytes
    )


@pytest.mark.parametrize(
    "image",
    [
        _image(unsupported_reason=UnsupportedImageReason.COLOR_SPACE),
        _image(
            filters=("/FlateDecode",),
            unsupported_reason=UnsupportedImageReason.FILTER,
        ),
        _image(dpi=150.0, jpeg_quality=85),
        _image(dpi=None, jpeg_quality=95),
    ],
    ids=["color_space", "flate", "within_dpi", "unknown_dpi"],
)
def test_kept_image_has_no_estimated_gain(image):
    _assert_no_gain(
        _estimate(_analysis(image), _options())
    )


def test_image_missing_from_plan_is_counted_as_kept():
    _assert_no_gain(
        PdfCompressionEstimator().estimate(
            _analysis(_image()),
            PdfCompressionPlan(images=()),
        )
    )


def test_recompression_is_estimated_without_resize():
    estimate = _estimate(
        _analysis(_image(dpi=150.0, jpeg_quality=95)),
        _options(),
    )

    assert (
        estimate.estimated_max_size_bytes
        < estimate.original_size_bytes
    )
    # Görsel dışı baytlar korunur.
    assert estimate.estimated_min_size_bytes > 2_000_000


def test_maximum_never_exceeds_original():
    # Düşük kaliteli kaynak, yüksek hedefle büyüyebilir.
    estimate = _estimate(
        _analysis(_image(dpi=210.0, jpeg_quality=20)),
        _options(quality=95),
    )

    assert (
        estimate.estimated_min_size_bytes
        <= estimate.estimated_max_size_bytes
        == estimate.original_size_bytes
    )


@pytest.mark.parametrize(
    ("unreferenced_bytes", "expected_maximum"),
    [
        # %1'in altında kazançta kaynak yayınlanır; tavan da odur.
        (99_000, 10_000_000),
        (101_000, 9_899_000),
    ],
)
def test_maximum_is_original_below_gain_threshold(
    unreferenced_bytes,
    expected_maximum,
):
    analysis = replace(
        _analysis(),
        unreferenced_bytes=unreferenced_bytes,
    )

    estimate = _estimate(analysis, _options())

    assert estimate.estimated_max_size_bytes == pytest.approx(
        expected_maximum,
        abs=PdfCompressionEstimator._CONTAINER_OVERHEAD_BYTES,
    )


def test_dense_image_has_a_lower_minimum():
    # 2000x1000 piksel: 4 bit/piksel ve 1,6 bit/piksel.
    dense, sparse = (
        _estimate(
            _analysis(
                _image(stream_size=size, jpeg_quality=95),
                file_size=size,
            ),
            _options(),
        )
        for size in (1_000_000, 400_000)
    )

    assert (
        dense.estimated_min_size_bytes / 1_000_000
        < sparse.estimated_min_size_bytes / 400_000
    )


@pytest.mark.parametrize(
    ("field", "keeps_bytes"),
    [
        ("structure_bytes", True),
        ("compressible_bytes", True),
        ("unreferenced_bytes", False),
    ],
)
def test_non_image_savings_are_estimated(field, keeps_bytes):
    analysis = replace(_analysis(), **{field: 4_000_000})

    estimate = _estimate(analysis, _options())

    assert estimate.estimated_max_size_bytes < 10_000_000
    assert (
        estimate.estimated_min_size_bytes > 6_000_000
    ) is keeps_bytes


def _photo_jpeg(seed, size=(1200, 800)):
    """Fotoğraf benzeri: geçiş, keskin kenarlı şekiller, hafif gren."""
    randomizer = random.Random(seed)
    image = Image.linear_gradient("L").resize(size).convert("RGB")
    draw = ImageDraw.Draw(image)

    for _ in range(300):
        x, y = (randomizer.randrange(edge) for edge in size)
        width = randomizer.randrange(4, 80)
        draw.ellipse(
            (x, y, x + width, y + width),
            fill=tuple(randomizer.randbytes(3)),
        )

    grain = Image.frombytes(
        "RGB",
        size,
        randomizer.randbytes(size[0] * size[1] * 3),
    )
    output = BytesIO()
    Image.blend(image, grain, 0.03).save(
        output,
        format="JPEG",
        quality=95,
    )

    return output.getvalue()


def _jpeg_stream(pdf, seed, size=(1200, 800)):
    stream = Stream(pdf, _photo_jpeg(seed, size))
    stream.Type = Name.XObject
    stream.Subtype = Name.Image
    stream.Width, stream.Height = size
    stream.ColorSpace = Name.DeviceRGB
    stream.BitsPerComponent = 8
    stream.Filter = Name.DCTDecode

    return pdf.make_indirect(stream)


def _create_mixed_pdf(path):
    """Paylaşılan yüksek DPI, DPI sınırı altı, text ve vektör."""
    pdf = Pdf.new()
    shared = _jpeg_stream(pdf, 1)
    low_dpi = _jpeg_stream(pdf, 2, (600, 400))

    for _ in range(2):
        pdf.pages.append(
            pikepdf.Page(
                Dictionary(
                    Type=Name.Page,
                    MediaBox=[0, 0, 600, 800],
                    Resources=Dictionary(
                        XObject=Dictionary(Big=shared, Small=low_dpi)
                    ),
                    Contents=pdf.make_stream(
                        b"10 10 100 100 re S "
                        b"q 300 0 0 200 20 500 cm /Big Do Q "
                        b"q 300 0 0 200 20 200 cm /Small Do Q"
                    ),
                )
            )
        )

    pdf.save(path, compress_streams=False)

    return path


@pytest.mark.parametrize(
    "profile",
    [
        CompressionProfile.LIGHT,
        CompressionProfile.BALANCED,
        CompressionProfile.STRONG,
    ],
)
def test_real_engine_output_is_inside_estimate(tmp_path, profile):
    source = _create_mixed_pdf(tmp_path / "source.pdf")
    analysis = PdfAnalysisService().analyze(source)
    plan = AdaptiveCompressionPlanner().create_plan(
        analysis,
        get_preset_options(profile),
    )

    estimate = PdfCompressionEstimator().estimate(analysis, plan)
    result = PdfStructureCompressionEngine().apply(
        source,
        tmp_path / "output.pdf",
        plan,
    )

    assert analysis.image_count == 2
    assert (
        estimate.estimated_min_size_bytes
        <= min(
            result.output_size_bytes,
            result.original_size_bytes,
        )
        <= estimate.estimated_max_size_bytes
    )


def test_flate_saving_lowers_both_bounds():
    analysis = PdfAnalysisResult(
        source_path=Path("source.pdf"),
        file_size_bytes=1_000_000,
        page_count=1,
        images=(),
        text_page_count=1,
        vector_page_count=0,
        compressible_bytes=200_000,
    )
    options = _options()

    plain = _estimate(analysis, options)
    saving = _estimate(
        replace(analysis, flate_saving_bytes=100_000),
        options,
    )

    assert plain.estimated_min_size_bytes - saving.estimated_min_size_bytes == 200_000
    assert plain.estimated_max_size_bytes - saving.estimated_max_size_bytes == 50_000
