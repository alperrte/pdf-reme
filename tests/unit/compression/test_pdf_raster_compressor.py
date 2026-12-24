import hashlib
import logging
import os
import random
import subprocess
import sys
import tempfile
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, String
from PIL import Image

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
    SourceRejectedError,
)
from pdf_reme.application.compression.options import (
    CompressionProfile,
)
from pdf_reme.application.compression.presets import get_preset_options
from pdf_reme.infrastructure.pdf import pdf_raster_compressor
from pdf_reme.infrastructure.pdf.pdf_compression_pipeline import (
    PdfCompressionPipeline,
)
from pdf_reme.infrastructure.pdf.pdf_output_validator import (
    PdfOutputValidator,
)
from pdf_reme.infrastructure.pdf.pdf_page_renderer import (
    MAX_PAGE_PIXELS,
    open_document,
    raster_page_content,
    render_size,
)
from pdf_reme.infrastructure.pdf.pdf_raster_compressor import (
    PdfRasterCompressor,
)

BALANCED = get_preset_options(CompressionProfile.BALANCED)
RASTER = replace(BALANCED, allow_raster_fallback=True)
PAGE = (200, 300)
MARK = b"0 g 0 0 50 50 re f"
SOURCE_ROOT = Path(__file__).parents[3] / "src"


@pytest.fixture(autouse=True)
def temp_root(tmp_path, monkeypatch):
    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))

    yield root

    assert list(root.iterdir()) == []


@pytest.fixture
def compressor():
    return PdfRasterCompressor()


@pytest.fixture
def pipeline():
    return PdfCompressionPipeline()


@pytest.fixture
def output(tmp_path):
    return tmp_path / "output" / "output.pdf"


def _pdf(path, contents=(MARK,), change=None, **save_options):
    with pikepdf.new() as pdf:
        for content in contents:
            page = pdf.add_blank_page(page_size=PAGE)
            page.obj.Contents = pdf.make_stream(content)

        if change is not None:
            change(pdf)

        pdf.save(path, **save_options)

    return path


def _vector_pdf(path, pages=1):
    """Yapı sıkıştırmasının küçültemediği, görüntüsü çok sade sayfalar:
    üstü beyazla kapatılmış binlerce rastgele dikdörtgen."""
    generator = random.Random(20)
    contents = []

    for number in range(pages):
        hidden = " ".join(
            f"{generator.random() * 200:.4f} {generator.random() * 300:.4f} "
            f"{generator.random():.4f} {generator.random():.4f} re f"
            for _ in range(5000)
        )
        shown = (
            f"1 g 0 0 200 300 re f 0 g {20 + number * 60} 20 50 50 re f "
            "BT /F1 12 Tf 20 250 Td (PDF-REME metin) Tj ET"
        )
        contents.append(f"{hidden} {shown}".encode())

    def add_font(pdf):
        font = Dictionary(
            Type=Name.Font,
            Subtype=Name.Type1,
            BaseFont=Name.Helvetica,
        )

        for page in pdf.pages:
            page.obj.Resources = Dictionary(Font=Dictionary(F1=font))

    return _pdf(path, contents, add_font)


def _form_xobject(pdf, content, width, height):
    stream = pdf.make_stream(content)
    stream.Type = Name.XObject
    stream.Subtype = Name.Form
    stream.BBox = Array([0, 0, width, height])

    return stream


def _annotate(pdf, **entries):
    annotation = pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Rect=Array([100, 100, 160, 140]),
            **entries,
        )
    )
    pdf.pages[0].obj.Annots = Array([annotation])

    return annotation


def _page_image(candidate, index=0):
    with pikepdf.open(candidate) as pdf:
        image = pdf.pages[index].obj.Resources.XObject.Im0

        with Image.open(BytesIO(image.read_raw_bytes())) as decoded:
            decoded.load()

            return decoded


def _is_dark(image, x, y):
    return image.convert("L").getpixel((x, y)) < 64


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assert_reason(error, reason):
    assert error.value.reason == reason


def _forbidden(*args, **kwargs):
    raise AssertionError("raster çağrıldı")


class _ForbiddenRaster:
    estimate_size = apply = staticmethod(_forbidden)


class _FailingRaster:
    def __init__(self, error, during):
        self._error = error
        self._during = during

    def estimate_size(self, *args):
        if self._during == "estimate_size":
            raise self._error

        return 0

    def apply(self, *args, **kwargs):
        raise self._error


# --- Sayfa geometrisi ve görünüm ---


@pytest.mark.parametrize(
    ("rotation", "size", "corner"),
    [
        (0, (200, 300), (10, 290)),
        (90, (300, 200), (10, 10)),
        (180, (200, 300), (190, 10)),
        (270, (300, 200), (290, 190)),
    ],
)
def test_rotation_is_drawn_into_the_image(
    tmp_path, compressor, rotation, size, corner
):
    def rotate(pdf):
        pdf.pages[0].obj.Rotate = rotation

    source = _pdf(tmp_path / "source.pdf", change=rotate)
    candidate = tmp_path / "candidate.pdf"

    compressor.apply(source, candidate, 72, 80)

    image = _page_image(candidate)
    assert image.size == size
    assert _is_dark(image, *corner)
    assert not _is_dark(image, size[0] // 2, size[1] // 2)

    with pikepdf.open(candidate) as pdf:
        assert "/Rotate" not in pdf.pages[0].obj
        assert [float(v) for v in pdf.pages[0].obj.MediaBox] == [0, 0, *size]


def test_crop_box_and_user_unit_give_the_visible_size(tmp_path, compressor):
    def shape(pdf):
        pdf.pages[0].obj.CropBox = Array([50, 50, 150, 250])
        pdf.pages[1].obj.UserUnit = 2

    source = _pdf(
        tmp_path / "source.pdf",
        (b"0 g 50 50 30 30 re f", MARK),
        shape,
    )
    candidate = tmp_path / "candidate.pdf"

    compressor.apply(source, candidate, 72, 80)

    cropped, scaled = _page_image(candidate, 0), _page_image(candidate, 1)
    assert cropped.size == (100, 200)
    assert _is_dark(cropped, 10, 190)
    assert scaled.size == (400, 600)
    assert _is_dark(scaled, 10, 590)

    with pikepdf.open(candidate) as pdf:
        assert [float(v) for v in pdf.pages[0].obj.MediaBox] == [0, 0, 100, 200]
        assert float(pdf.pages[1].obj.UserUnit) == 2
        assert [float(v) for v in pdf.pages[1].obj.MediaBox] == [0, 0, *PAGE]


def test_page_order_is_kept(tmp_path, compressor):
    source = _pdf(
        tmp_path / "source.pdf",
        [f"0 g {60 * n} 0 50 50 re f".encode() for n in range(3)],
    )
    candidate = tmp_path / "candidate.pdf"

    compressor.apply(source, candidate, 72, 80)

    for index in range(3):
        assert _is_dark(_page_image(candidate, index), 60 * index + 25, 275)


def test_transparent_background_becomes_white(tmp_path, compressor):
    source = _pdf(tmp_path / "source.pdf")
    candidate = tmp_path / "candidate.pdf"

    compressor.apply(source, candidate, 72, 80)

    image = _page_image(candidate)
    assert image.mode == "L"
    assert image.getpixel((150, 20)) == 255


def test_coloured_page_stays_rgb(tmp_path, compressor):
    source = _pdf(tmp_path / "source.pdf", (b"1 0 0 rg 0 0 200 300 re f",))
    candidate = tmp_path / "candidate.pdf"

    compressor.apply(source, candidate, 72, 80)

    image = _page_image(candidate)
    assert image.mode == "RGB"
    red, green, blue = image.getpixel((100, 150))
    assert red > 200 and green < 60 and blue < 60


@pytest.mark.parametrize("need_appearances", [False, True])
def test_filled_form_value_stays_visible(
    tmp_path, compressor, need_appearances
):
    def add_field(pdf):
        widget = _annotate(
            pdf,
            Subtype=Name.Widget,
            FT=Name.Tx,
            T=String("ad"),
            AP=Dictionary(
                N=_form_xobject(pdf, b"0 g 5 5 50 30 re f", 60, 40)
            ),
        )

        # Değeri boş alan, güncel olmayan görünümde de kayıp vermez.
        widget.V = String("" if need_appearances else "Şükrü İğde")
        pdf.Root.AcroForm = Dictionary(
            Fields=Array([widget]),
            NeedAppearances=need_appearances,
        )

    source = _pdf(tmp_path / "source.pdf", change=add_field)
    before = _sha256(source)
    candidate = tmp_path / "candidate.pdf"

    compressor.apply(source, candidate, 72, 80)

    assert _is_dark(_page_image(candidate), 130, 180)
    assert _sha256(source) == before

    with pikepdf.open(candidate) as pdf:
        assert "/AcroForm" not in pdf.Root
        assert "/Annots" not in pdf.pages[0].obj


def test_checked_box_and_annotation_stay_visible(tmp_path, compressor):
    def add_annotations(pdf):
        box = _form_xobject(pdf, b"0 g 0 0 40 40 re f", 40, 40)
        check = Dictionary(
            Type=Name.Annot,
            Subtype=Name.Widget,
            FT=Name.Btn,
            Rect=Array([20, 200, 60, 240]),
            V=Name.Yes,
            AS=Name.Yes,
            AP=Dictionary(N=Dictionary(Yes=box)),
        )
        square = Dictionary(
            Type=Name.Annot,
            Subtype=Name.Square,
            Rect=Array([100, 100, 160, 140]),
            AP=Dictionary(
                N=_form_xobject(pdf, b"1 0 0 rg 0 0 60 40 re f", 60, 40)
            ),
        )
        pdf.pages[0].obj.Annots = Array([check, square])

    source = _pdf(tmp_path / "source.pdf", change=add_annotations)
    candidate = tmp_path / "candidate.pdf"

    compressor.apply(source, candidate, 72, 80)

    image = _page_image(candidate).convert("RGB")
    assert _is_dark(image, 40, 80)
    red, green, _ = image.getpixel((130, 180))
    assert red > 200 and green < 60


# --- Güvenle çizilemeyen belgeler ---


def _xfa(pdf):
    pdf.Root.AcroForm = Dictionary(Fields=Array([]), XFA=String("<xdp/>"))


def _stale_appearance(pdf):
    widget = _annotate(
        pdf,
        Subtype=Name.Widget,
        FT=Name.Tx,
        V=String("değer"),
        AP=Dictionary(N=_form_xobject(pdf, b"", 60, 40)),
    )
    pdf.Root.AcroForm = Dictionary(
        Fields=Array([widget]),
        NeedAppearances=True,
    )


def _missing_appearance(pdf):
    _annotate(pdf, Subtype=Name.Widget, FT=Name.Tx, V=String("değer"))


def _value_on_parent(pdf):
    parent = pdf.make_indirect(Dictionary(FT=Name.Tx, V=String("değer")))
    _annotate(pdf, Subtype=Name.Widget, Parent=parent)


def _list_value(pdf):
    _annotate(pdf, Subtype=Name.Widget, FT=Name.Ch, V=Array([String("a")]))


def _missing_check_state(pdf):
    _annotate(
        pdf,
        Subtype=Name.Widget,
        FT=Name.Btn,
        V=Name.Yes,
        AS=Name.Yes,
        AP=Dictionary(N=Dictionary(Off=_form_xobject(pdf, b"", 60, 40))),
    )


def _free_text(pdf):
    _annotate(pdf, Subtype=Name.FreeText, Contents=String("not"))


def _unembedded_cid_font(pdf):
    pdf.pages[0].obj.Resources = Dictionary(
        Font=Dictionary(
            F1=pdf.make_indirect(
                Dictionary(
                    Type=Name.Font,
                    Subtype=Name.CIDFontType2,
                    BaseFont=Name.Arial,
                    FontDescriptor=Dictionary(Type=Name.FontDescriptor),
                )
            )
        )
    )


def _zero_user_unit(pdf):
    pdf.pages[0].obj.UserUnit = 0


def _empty_page_box(pdf):
    pdf.pages[0].obj.MediaBox = Array([0, 0, 0, 300])


@pytest.mark.parametrize(
    "change",
    [
        _xfa,
        _stale_appearance,
        _missing_appearance,
        _value_on_parent,
        _list_value,
        _missing_check_state,
        _free_text,
        _unembedded_cid_font,
        _zero_user_unit,
        _empty_page_box,
    ],
)
@pytest.mark.filterwarnings("ignore::pikepdf.PageCopyWarning")
def test_document_that_would_lose_content_is_refused(
    tmp_path, compressor, change
):
    source = _pdf(tmp_path / "source.pdf", change=change)
    candidate = tmp_path / "candidate.pdf"

    with pytest.raises(CompressionError) as error:
        compressor.apply(source, candidate, 72, 80)

    _assert_reason(error, CompressionErrorReason.RASTER_UNAVAILABLE)
    assert not candidate.exists()


def test_empty_fields_do_not_block_raster(tmp_path, compressor):
    def add_fields(pdf):
        unchecked = Dictionary(
            Type=Name.Annot,
            Subtype=Name.Widget,
            FT=Name.Btn,
            Rect=Array([0, 0, 10, 10]),
            V=Name.Off,
        )
        untouched = Dictionary(
            Type=Name.Annot,
            Subtype=Name.Widget,
            FT=Name.Tx,
            Rect=Array([20, 0, 30, 10]),
        )
        pdf.pages[0].obj.Annots = Array([unchecked, untouched])

    source = _pdf(tmp_path / "source.pdf", change=add_fields)

    assert compressor.apply(source, tmp_path / "candidate.pdf", 72, 80) > 0


def test_unreadable_render_input_is_reported(tmp_path):
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"PDF degil")

    for path in (broken, tmp_path / "missing.pdf"):
        with (
            pytest.raises(CompressionError) as error,
            open_document(path),
        ):
            pass

        _assert_reason(error, CompressionErrorReason.RASTER_UNAVAILABLE)


@pytest.mark.parametrize("method", ["apply", "estimate_size"])
@pytest.mark.parametrize("protection", ["encrypted", "signed"])
def test_protected_source_is_rejected(
    tmp_path, compressor, method, protection
):
    def sign(pdf):
        pdf.Root.Perms = Dictionary(
            DocMDP=Dictionary(
                Type=Name.Sig,
                ByteRange=[0, 1, 2, 3],
                Contents=String(bytes(8)),
            )
        )

    source = _pdf(
        tmp_path / "source.pdf",
        change=sign if protection == "signed" else None,
        encryption=(
            pikepdf.Encryption(owner="o", user="")
            if protection == "encrypted"
            else None
        ),
    )
    arguments = [source, tmp_path / "candidate.pdf", 72, 80]

    if method == "estimate_size":
        del arguments[1]

    with pytest.raises(SourceRejectedError):
        getattr(compressor, method)(*arguments)

    assert not (tmp_path / "candidate.pdf").exists()


# --- Sınırlar, metadata, iptal ---


def test_render_size_is_limited():
    assert render_size(595, 842, 150) == (1240, 1754)

    width, height = render_size(3000, 3000, 200)
    assert width * height <= MAX_PAGE_PIXELS
    assert width > 4000

    width, height = render_size(40_000, 10, 100)
    assert width == 30_000

    with pytest.raises(CompressionError) as error:
        render_size(144_000, 144_000, 200)

    _assert_reason(error, CompressionErrorReason.RASTER_UNAVAILABLE)


def test_oversized_page_is_drawn_at_lower_resolution(tmp_path, compressor):
    def enlarge(pdf):
        pdf.pages[0].obj.MediaBox = Array([0, 0, 3000, 3000])

    source = _pdf(tmp_path / "source.pdf", change=enlarge)
    candidate = tmp_path / "candidate.pdf"

    compressor.apply(source, candidate, 300, 60)

    width, height = _page_image(candidate).size
    assert width * height <= MAX_PAGE_PIXELS

    with pikepdf.open(candidate) as pdf:
        assert [float(v) for v in pdf.pages[0].obj.MediaBox] == [
            0,
            0,
            3000,
            3000,
        ]


def test_only_metadata_is_carried_over(tmp_path, compressor):
    def add_content(pdf):
        script = Dictionary(
            S=Name.JavaScript,
            JS=String("app.alert('gizli')"),
        )
        attachment = pikepdf.AttachedFileSpec(pdf, b"ek dosya icerigi")
        pdf.attachments["ek.txt"] = attachment
        pdf.Root.OpenAction = script
        with pdf.open_metadata() as metadata:
            metadata["dc:title"] = "XMP başlığı"

        # open_metadata, Info başlığını XMP ile eşitler; sonra yazılır.
        pdf.docinfo["/Title"] = "Başlık"
        pdf.docinfo["/Trapped"] = Name.Unknown

    source = _pdf(tmp_path / "source.pdf", change=add_content)
    candidate = tmp_path / "candidate.pdf"

    compressor.apply(source, candidate, 72, 80)

    with pikepdf.open(candidate) as pdf:
        assert set(pdf.Root.keys()) == {"/Type", "/Pages", "/Metadata"}
        assert str(pdf.docinfo["/Title"]) == "Başlık"
        assert pdf.docinfo["/Trapped"] == Name.Unknown
        assert "XMP başlığı".encode() in pdf.Root.Metadata.read_bytes()
        assert not pdf.attachments


def test_existing_candidate_is_not_overwritten(tmp_path, compressor):
    source = _pdf(tmp_path / "source.pdf")
    candidate = tmp_path / "candidate.pdf"
    candidate.write_bytes(b"var olan")

    with pytest.raises(FileExistsError):
        compressor.apply(source, candidate, 72, 80)

    assert candidate.read_bytes() == b"var olan"


def test_candidate_over_the_size_limit_is_not_written(tmp_path, compressor):
    source = _pdf(tmp_path / "source.pdf")
    candidate = tmp_path / "candidate.pdf"

    assert compressor.apply(source, candidate, 72, 80, size_limit=10) is None
    assert not candidate.exists()


def test_estimate_matches_uniform_pages(tmp_path, compressor):
    source = _pdf(tmp_path / "source.pdf", [MARK] * 8)

    estimate = compressor.estimate_size(source, 100, 70)
    size = compressor.apply(source, tmp_path / "candidate.pdf", 100, 70)

    assert 0.6 * size < estimate <= size


def test_cancellation_is_checked_between_pages(
    tmp_path, compressor, monkeypatch
):
    source = _pdf(tmp_path / "source.pdf", [MARK] * 3)
    candidate = tmp_path / "candidate.pdf"
    token = CancellationToken()
    drawn = []
    render = pdf_raster_compressor.render_page

    def render_then_cancel(*args):
        drawn.append(args[1])
        token.cancel()

        return render(*args)

    monkeypatch.setattr(
        pdf_raster_compressor, "render_page", render_then_cancel
    )

    with pytest.raises(CompressionCancelled):
        compressor.apply(source, candidate, 72, 80, token)

    assert drawn == [0]
    assert not candidate.exists()


def test_raster_runs_on_worker_thread_without_qt_application(tmp_path):
    source = _pdf(tmp_path / "source.pdf")
    candidate = tmp_path / "candidate.pdf"
    script = """
import sys, threading
from PySide6.QtCore import QCoreApplication
from pdf_reme.infrastructure.pdf.pdf_raster_compressor import (
    PdfRasterCompressor,
)

sizes = []
thread = threading.Thread(
    target=lambda: sizes.append(
        PdfRasterCompressor().apply(sys.argv[1], sys.argv[2], 72, 80)
    )
)
thread.start()
thread.join()
assert QCoreApplication.instance() is None
assert sizes
"""

    subprocess.run(
        [sys.executable, "-c", script, str(source), str(candidate)],
        check=True,
        env={**os.environ, "PYTHONPATH": str(SOURCE_ROOT)},
        timeout=60,
    )

    assert candidate.exists()


# --- Aday doğrulaması ---


def _drop_page(pdf):
    del pdf.pages[1]


def _swap_images(pdf):
    first, second = pdf.pages[0].obj, pdf.pages[1].obj
    first.Resources, second.Resources = second.Resources, first.Resources


def _jpeg(mode, size):
    buffer = BytesIO()
    Image.new(mode, size, "white").save(buffer, format="JPEG")

    return buffer.getvalue()


def _image_of(pdf):
    return pdf.pages[0].obj.Resources.XObject.Im0


def _blank_page(pdf):
    image = _image_of(pdf)
    image.write(_jpeg("L", PAGE), filter=Name.DCTDecode)


def _wrong_page_size(pdf):
    page = pdf.pages[0].obj
    page.MediaBox = Array([0, 0, 201, 300])
    page.Contents.write(raster_page_content(201, 300))


def _moved_box(pdf):
    pdf.pages[0].obj.MediaBox = Array([10, 0, 210, 300])


def _rotated_page(pdf):
    pdf.pages[0].obj.Rotate = 180


def _extra_annotation(pdf):
    _annotate(pdf, Subtype=Name.Link)


def _extra_action(pdf):
    pdf.Root.OpenAction = Dictionary(S=Name.JavaScript, JS=String("x"))


def _extra_drawing(pdf):
    contents = pdf.pages[0].obj.Contents
    contents.write(contents.read_bytes() + b" 0 0 200 300 re f")


def _extra_resource(pdf):
    pdf.pages[0].obj.Resources.Font = Dictionary()


def _unfiltered_image(pdf):
    _image_of(pdf).write(bytes(PAGE[0] * PAGE[1]))


def _wrong_dimensions(pdf):
    _image_of(pdf).write(_jpeg("L", (100, 150)), filter=Name.DCTDecode)


def _wrong_colour_space(pdf):
    _image_of(pdf).write(_jpeg("RGB", PAGE), filter=Name.DCTDecode)


def _truncated_image(pdf):
    image = _image_of(pdf)
    data = image.read_raw_bytes()
    image.write(data[: len(data) // 2], filter=Name.DCTDecode)


def _tiny_image(pdf):
    image = _image_of(pdf)
    image.write(_jpeg("L", (20, 30)), filter=Name.DCTDecode)
    image.Width, image.Height = 20, 30


@pytest.fixture
def raster_pair(tmp_path, compressor):
    source = _pdf(
        tmp_path / "source.pdf",
        (MARK, b"0 g 140 240 50 50 re f"),
    )
    candidate = tmp_path / "candidate.pdf"
    compressor.apply(source, candidate, 72, 80)

    return source, candidate


def _tamper(candidate, change):
    with pikepdf.open(candidate, allow_overwriting_input=True) as pdf:
        change(pdf)
        pdf.save(candidate)


def test_resaved_candidate_is_accepted(raster_pair):
    source, candidate = raster_pair
    _tamper(candidate, lambda pdf: None)

    PdfOutputValidator().validate_raster(source, candidate)


@pytest.mark.parametrize(
    "change",
    [
        _drop_page,
        _swap_images,
        _blank_page,
        _wrong_page_size,
        _moved_box,
        _rotated_page,
        _extra_annotation,
        _extra_action,
        _extra_drawing,
        _extra_resource,
        _unfiltered_image,
        _wrong_dimensions,
        _wrong_colour_space,
        _truncated_image,
        _tiny_image,
    ],
)
def test_broken_raster_candidate_is_rejected(raster_pair, change):
    source, candidate = raster_pair
    _tamper(candidate, change)

    with pytest.raises(CompressionError) as error:
        PdfOutputValidator().validate_raster(source, candidate)

    _assert_reason(error, CompressionErrorReason.OUTPUT_INVALID)


@pytest.mark.parametrize("damage", ["encrypted", "garbage"])
def test_unusable_raster_candidate_is_rejected(raster_pair, damage):
    source, candidate = raster_pair

    if damage == "garbage":
        candidate.write_bytes(b"PDF degil")
    else:
        with pikepdf.open(candidate, allow_overwriting_input=True) as pdf:
            pdf.save(
                candidate,
                encryption=pikepdf.Encryption(owner="o", user=""),
            )

    with pytest.raises(CompressionError) as error:
        PdfOutputValidator().validate_raster(source, candidate)

    _assert_reason(error, CompressionErrorReason.OUTPUT_INVALID)


def test_rejected_candidate_is_removed(tmp_path):
    class RejectingValidator:
        def validate_raster(self, *args):
            raise CompressionError(
                CompressionErrorReason.OUTPUT_INVALID, "bozuk"
            )

    source = _pdf(tmp_path / "source.pdf")
    candidate = tmp_path / "candidate.pdf"

    with pytest.raises(CompressionError):
        PdfRasterCompressor(RejectingValidator()).apply(
            source, candidate, 72, 80
        )

    assert not candidate.exists()


# --- Akış: izin, hedef, seçim ---


@pytest.mark.parametrize(
    "profile",
    [
        CompressionProfile.LIGHT,
        CompressionProfile.BALANCED,
        CompressionProfile.STRONG,
    ],
)
@pytest.mark.parametrize("target", [None, 1000])
def test_no_raster_without_permission(
    tmp_path, pipeline, output, profile, target
):
    source = _vector_pdf(tmp_path / "source.pdf")
    pipeline._raster_compressor = _ForbiddenRaster()
    options = replace(get_preset_options(profile), target_size_bytes=target)

    outcome = pipeline.compress(source, output, options)

    assert not outcome.rasterized

    with pikepdf.open(output) as pdf:
        assert b"PDF-REME metin" in pdf.pages[0].obj.Contents.read_bytes()


def test_permitted_raster_reaches_the_target(tmp_path, pipeline, output):
    source = _vector_pdf(tmp_path / "source.pdf", pages=2)
    before = _sha256(source)
    target = source.stat().st_size // 4
    options = replace(RASTER, target_size_bytes=target)

    outcome = pipeline.compress(source, output, options)

    assert outcome.rasterized
    assert outcome.target_reached
    assert not outcome.floor_reached
    assert not outcome.original_preserved
    assert outcome.output_size_bytes == output.stat().st_size <= target
    assert outcome.page_count == 2
    assert outcome.attempt_count >= 2
    assert outcome.changed_image_count == 0
    assert outcome.skipped_image_count == 0
    assert outcome.unsupported_image_count == 0
    assert _sha256(source) == before


def test_without_target_raster_replaces_a_useless_structure_result(
    tmp_path, pipeline, output
):
    source = _vector_pdf(tmp_path / "source.pdf")

    outcome = pipeline.compress(source, output, RASTER)

    assert outcome.rasterized
    assert outcome.attempt_count == 2
    assert outcome.output_size_bytes < source.stat().st_size
    assert not outcome.floor_reached


def test_unreachable_target_reports_the_floor(tmp_path, pipeline, output):
    source = _vector_pdf(tmp_path / "source.pdf")
    options = replace(RASTER, target_size_bytes=100)

    outcome = pipeline.compress(source, output, options)

    assert outcome.rasterized
    assert not outcome.target_reached
    assert outcome.floor_reached


@pytest.mark.parametrize("target_ratio", [None, 0.9])
def test_raster_is_not_tried_when_structure_is_enough(
    tmp_path, pipeline, output, target_ratio
):
    def add_image(pdf):
        data = BytesIO()
        Image.frombytes(
            "RGB", (600, 400), random.Random(21).randbytes(600 * 400 * 3)
        ).save(data, format="JPEG", quality=95)
        image = pdf.make_stream(data.getvalue())
        image.Type = Name.XObject
        image.Subtype = Name.Image
        image.Width, image.Height = 600, 400
        image.ColorSpace = Name.DeviceRGB
        image.BitsPerComponent = 8
        image.Filter = Name.DCTDecode
        pdf.pages[0].obj.Resources = Dictionary(
            XObject=Dictionary(Im1=image)
        )

    source = _pdf(
        tmp_path / "source.pdf",
        (b"q 150 0 0 100 20 100 cm /Im1 Do Q",),
        add_image,
    )
    pipeline._raster_compressor = _ForbiddenRaster()
    target = target_ratio and int(source.stat().st_size * target_ratio)

    outcome = pipeline.compress(
        source, output, replace(RASTER, target_size_bytes=target)
    )

    assert not outcome.rasterized
    assert not outcome.original_preserved
    assert outcome.changed_image_count == 1


@pytest.mark.parametrize("skip_estimate", [False, True])
def test_bigger_raster_is_never_published(
    tmp_path, pipeline, output, monkeypatch, skip_estimate
):
    """Kestirim büyümeyi görür; kaçırsa bile boyut sınırı durdurur."""

    def add_font(pdf):
        pdf.pages[0].obj.Resources = Dictionary(
            Font=Dictionary(
                F1=Dictionary(
                    Type=Name.Font,
                    Subtype=Name.Type1,
                    BaseFont=Name.Helvetica,
                )
            )
        )

    source = _pdf(
        tmp_path / "source.pdf",
        (b"BT /F1 12 Tf 20 250 Td (PDF-REME metin) Tj ET",),
        add_font,
    )
    compressor = pipeline._raster_compressor

    if skip_estimate:
        monkeypatch.setattr(compressor, "estimate_size", lambda *args: 0)
    else:
        monkeypatch.setattr(compressor, "apply", _forbidden)

    outcome = pipeline.compress(source, output, RASTER)

    assert not outcome.rasterized
    assert outcome.original_preserved
    assert _sha256(output) == _sha256(source)


@pytest.mark.parametrize("during", ["estimate_size", "apply"])
@pytest.mark.parametrize(
    "reason",
    [
        CompressionErrorReason.OUTPUT_INVALID,
        CompressionErrorReason.RASTER_UNAVAILABLE,
    ],
)
def test_failed_raster_keeps_the_structure_result(
    tmp_path, pipeline, output, caplog, during, reason
):
    source = _vector_pdf(tmp_path / "source.pdf")
    pipeline._raster_compressor = _FailingRaster(
        CompressionError(reason, "raster olmadı"), during
    )

    with caplog.at_level(logging.WARNING):
        outcome = pipeline.compress(
            source, output, replace(RASTER, target_size_bytes=100)
        )

    assert not outcome.rasterized
    assert output.exists()
    assert "raster olmadı" in caplog.text


@pytest.mark.parametrize(
    "error",
    [
        PermissionError("izin yok"),
        CompressionError(CompressionErrorReason.DISK_FULL, "disk dolu"),
    ],
)
def test_other_raster_errors_are_not_swallowed(
    tmp_path, pipeline, output, error
):
    source = _vector_pdf(tmp_path / "source.pdf")

    for during in ("estimate_size", "apply"):
        pipeline._raster_compressor = _FailingRaster(error, during)

        with pytest.raises(type(error)):
            pipeline.compress(source, output, RASTER)

        assert not output.exists()


def test_source_change_is_seen_before_raster_attempts(
    tmp_path, pipeline, output, monkeypatch
):
    source = _vector_pdf(tmp_path / "source.pdf")

    def change_source(*args):
        with source.open("ab") as handle:
            handle.write(b"\n")

        return 0

    compressor = pipeline._raster_compressor
    monkeypatch.setattr(compressor, "estimate_size", change_source)
    monkeypatch.setattr(compressor, "apply", _forbidden)

    with pytest.raises(CompressionError) as error:
        pipeline.compress(source, output, RASTER)

    _assert_reason(error, CompressionErrorReason.SOURCE_CHANGED)
    assert not output.exists()


def test_cancelled_raster_leaves_no_output(
    tmp_path, pipeline, output, monkeypatch
):
    source = _vector_pdf(tmp_path / "source.pdf", pages=3)
    token = CancellationToken()
    render = pdf_raster_compressor.render_page

    def render_then_cancel(*args):
        token.cancel()

        return render(*args)

    monkeypatch.setattr(
        pdf_raster_compressor, "render_page", render_then_cancel
    )

    with pytest.raises(CompressionCancelled):
        pipeline.compress(source, output, RASTER, token)

    assert not output.exists()
