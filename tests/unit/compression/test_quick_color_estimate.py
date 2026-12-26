"""Renk çevirme tahmininin, birkaç sayfaya dayanan hızlı ilk hali."""

import random
import tempfile
from io import BytesIO

import pikepdf
import pytest
from pikepdf import Dictionary, Name
from PIL import Image

from pdf_reme.application.color_mode import ColorMode
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.application.compression.errors import SourceRejectedError
from pdf_reme.application.compression.options import CompressionProfile
from pdf_reme.application.compression.presets import get_preset_options
from pdf_reme.infrastructure.pdf.pdf_compression_pipeline import (
    PdfCompressionPipeline,
)
from pdf_reme.infrastructure.pdf.pdf_page_sampler import (
    MAX_SAMPLE_PAGES,
    write_page_sample,
)

PAGES = 24


@pytest.fixture(autouse=True)
def temp_root(tmp_path, monkeypatch):
    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))

    yield root

    assert list(root.iterdir()) == []


@pytest.fixture
def pipeline():
    return PdfCompressionPipeline()


def _photo(rng, side):
    small = Image.frombytes("RGB", (40, 40), rng.randbytes(40 * 40 * 3))
    buffer = BytesIO()
    small.resize((side, side), Image.Resampling.BICUBIC).save(
        buffer, format="JPEG", quality=92
    )
    return buffer.getvalue()


def _scanned_pdf(path, pages=PAGES, *, inherited=False, shared=False):
    """Her sayfada boyutu değişen renkli bir fotoğraf."""
    rng = random.Random(7)

    with pikepdf.new() as pdf:
        for number in range(pages):
            page = pdf.add_blank_page(page_size=(300, 300))
            page.obj.Contents = pdf.make_stream(
                b"1 0 0 rg 0 0 40 40 re f q 280 0 0 280 10 10 cm /Im Do Q"
            )

            if number and (inherited or shared):
                page.obj.Resources = pdf.pages[0].obj.Resources
                continue

            side = 300 + 40 * (number % 4)
            image = pdf.make_stream(
                _photo(rng, side),
                Type=Name.XObject,
                Subtype=Name.Image,
                Width=side,
                Height=side,
                ColorSpace=Name.DeviceRGB,
                BitsPerComponent=8,
                Filter=Name.DCTDecode,
            )
            page.obj.Resources = pdf.make_indirect(
                Dictionary(XObject=Dictionary(Im=image))
            )

        if inherited:
            pdf.Root.Pages.Resources = pdf.pages[0].obj.Resources

            for page in pdf.pages:
                del page.obj.Resources

        pdf.save(path)

    return path


@pytest.mark.parametrize("mode", [ColorMode.GRAYSCALE, ColorMode.BLACK_WHITE])
def test_quick_estimate_is_close_to_the_full_one(tmp_path, pipeline, mode):
    source = _scanned_pdf(tmp_path / "source.pdf")
    before = source.read_bytes()
    options = get_preset_options(CompressionProfile.BALANCED)

    quick = pipeline.quick_analyze(source, mode)
    estimate = pipeline.forecast(quick, options).estimate
    full = pipeline.forecast(
        pipeline.analyze(source, None, mode), options
    ).estimate

    assert quick.page_sample is not None
    assert quick.page_count == PAGES
    assert quick.original_size_bytes == len(before)
    assert estimate.original_size_bytes == full.original_size_bytes
    assert (
        estimate.estimated_min_size_bytes
        <= full.estimated_midpoint_bytes
        <= estimate.estimated_max_size_bytes
    )
    assert estimate.estimated_midpoint_bytes == pytest.approx(
        full.estimated_midpoint_bytes, rel=0.25
    )
    assert source.read_bytes() == before


def test_full_analysis_is_not_marked_as_a_sample(tmp_path, pipeline):
    source = _scanned_pdf(tmp_path / "source.pdf", pages=2)

    assert pipeline.analyze(source).page_sample is None


def test_short_documents_are_not_sampled(tmp_path, pipeline):
    source = _scanned_pdf(tmp_path / "source.pdf", pages=MAX_SAMPLE_PAGES)

    assert pipeline.quick_analyze(source, ColorMode.GRAYSCALE) is None


@pytest.mark.parametrize("layout", ["inherited", "shared"])
def test_resources_used_by_every_page_are_counted_once(
    tmp_path, pipeline, layout
):
    """Örnek, bütün sayfaların ortak görselini taşır; zaman kazandırmaz."""
    source = _scanned_pdf(tmp_path / "source.pdf", **{layout: True})

    assert pipeline.quick_analyze(source, ColorMode.GRAYSCALE) is None


def test_pages_without_content_are_not_sampled(tmp_path, pipeline):
    source = tmp_path / "source.pdf"

    with pikepdf.new() as pdf:
        for _ in range(PAGES):
            pdf.add_blank_page()

        pdf.save(source)

    assert pipeline.quick_analyze(source, ColorMode.GRAYSCALE) is None


def test_form_that_contains_itself_does_not_loop(tmp_path):
    source = _scanned_pdf(tmp_path / "source.pdf")

    with pikepdf.open(source) as pdf:
        form = pdf.make_stream(b"/Fm Do", Type=Name.XObject, Subtype=Name.Form)
        form.Resources = Dictionary(XObject=Dictionary(Fm=form))
        pdf.pages[0].obj.Resources.XObject.Fm = form

        assert write_page_sample(
            pdf, tmp_path / "sample.pdf", CancellationToken()
        )


def test_sample_leaves_out_annotations_of_other_pages(tmp_path):
    source = _scanned_pdf(tmp_path / "source.pdf")
    sample = tmp_path / "sample.pdf"

    with pikepdf.open(source) as pdf:
        for page in pdf.pages:
            page.obj.Annots = pikepdf.Array(
                [
                    Dictionary(
                        Type=Name.Annot,
                        Subtype=Name.Link,
                        Rect=[0, 0, 9, 9],
                        Dest=[pdf.pages[-1].obj, Name.Fit],
                    )
                ]
            )

        write_page_sample(pdf, sample, CancellationToken())

    with pikepdf.open(sample) as pdf:
        assert 1 <= len(pdf.pages) <= MAX_SAMPLE_PAGES
        assert all("/Annots" not in page.obj for page in pdf.pages)

    assert sample.stat().st_size < source.stat().st_size / 2


def test_cancelled_quick_estimate_leaves_nothing(tmp_path, pipeline):
    source = _scanned_pdf(tmp_path / "source.pdf")
    token = CancellationToken()
    token.cancel()

    with pytest.raises(CompressionCancelled):
        pipeline.quick_analyze(source, ColorMode.GRAYSCALE, token)


def test_damaged_source_is_rejected(tmp_path, pipeline):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-1.7\nbozuk")

    with pytest.raises(SourceRejectedError):
        pipeline.quick_analyze(source, ColorMode.GRAYSCALE)
