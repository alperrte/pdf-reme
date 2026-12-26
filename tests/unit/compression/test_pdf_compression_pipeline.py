import errno
import hashlib
import logging
import os
import random
import shutil
import tempfile
from dataclasses import replace
from io import BytesIO

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, Stream, String
from PIL import Image, ImageFilter

from pdf_reme.application.color_mode import ColorMode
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
    PdfCompressionOptions,
)
from pdf_reme.application.compression.presets import (
    STRONG_QUALITY_FLOOR,
    get_preset_options,
)
from pdf_reme.application.compression.progress import (
    CompressionStage,
    ProgressTracker,
)
from pdf_reme.application.compression.selection import (
    OriginalPreservedReason,
)
from pdf_reme.application.compression.target_optimizer import (
    TargetReachability,
)
from pdf_reme.infrastructure.pdf.pdf_compression_pipeline import (
    PdfCompressionPipeline,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import PdfImageUsage

BALANCED = get_preset_options(CompressionProfile.BALANCED)
TEXT = b"BT /F1 12 Tf 20 700 Td (PDF-REME metin) Tj ET"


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


@pytest.fixture
def output(tmp_path):
    return tmp_path / "output" / "output.pdf"


def _image_pdf(path):
    pixels = random.Random(18).randbytes(600 * 400 * 3)
    buffer = BytesIO()
    Image.frombytes("RGB", (600, 400), pixels).save(
        buffer,
        format="JPEG",
        quality=95,
    )

    with pikepdf.new() as pdf:
        image = Stream(pdf, buffer.getvalue())
        image.Type = Name.XObject
        image.Subtype = Name.Image
        image.Width = 600
        image.Height = 400
        image.ColorSpace = Name.DeviceRGB
        image.BitsPerComponent = 8
        image.Filter = Name.DCTDecode
        page = pdf.add_blank_page()
        page.obj.Resources = Dictionary(
            XObject=Dictionary(Im1=pdf.make_indirect(image))
        )
        # 150x100 punto: 288 DPI.
        page.obj.Contents = pdf.make_stream(
            b"q 150 0 0 100 20 400 cm /Im1 Do Q"
        )
        pdf.save(path)

    return path


def _mixed_pdf(path, images=1, text_pages=0):
    """Sayfa başına bir 288 DPI görsel ve ardından metin sayfaları."""
    generator = random.Random(19)

    with pikepdf.new() as pdf:
        font = pdf.make_indirect(
            Dictionary(
                Type=Name.Font,
                Subtype=Name.Type1,
                BaseFont=Name.Helvetica,
            )
        )

        for _ in range(images):
            buffer = BytesIO()
            Image.frombytes(
                "RGB",
                (600, 400),
                generator.randbytes(600 * 400 * 3),
            ).save(buffer, format="JPEG", quality=95)
            image = Stream(pdf, buffer.getvalue())
            image.Type = Name.XObject
            image.Subtype = Name.Image
            image.Width = 600
            image.Height = 400
            image.ColorSpace = Name.DeviceRGB
            image.BitsPerComponent = 8
            image.Filter = Name.DCTDecode
            page = pdf.add_blank_page()
            page.obj.Resources = Dictionary(
                XObject=Dictionary(Im1=pdf.make_indirect(image))
            )
            page.obj.Contents = pdf.make_stream(
                b"q 150 0 0 100 20 400 cm /Im1 Do Q"
            )

        for _ in range(text_pages):
            page = pdf.add_blank_page()
            page.obj.Resources = Dictionary(Font=Dictionary(F1=font))
            page.obj.Contents = pdf.make_stream(TEXT)

        pdf.save(path)

    return path


def _text_pdf(path, encryption=False, pages=1, **root_entries):
    with pikepdf.new() as pdf:
        font = pdf.make_indirect(
            Dictionary(
                Type=Name.Font,
                Subtype=Name.Type1,
                BaseFont=Name.Helvetica,
            )
        )

        for _ in range(pages):
            page = pdf.add_blank_page()
            page.obj.Resources = Dictionary(Font=Dictionary(F1=font))
            page.obj.Contents = pdf.make_stream(TEXT)

        for key, value in root_entries.items():
            pdf.Root[f"/{key}"] = value

        pdf.save(
            path,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            encryption=encryption,
        )

    return path


def _signed_pdf(path):
    signature = Dictionary(
        Type=Name.Sig,
        ByteRange=[0, 10, 20, 10],
        Contents=String(bytes(16)),
    )
    field = Dictionary(FT=Name.Sig, T=String("imza"), V=signature)

    return _text_pdf(
        path,
        AcroForm=Dictionary(SigFlags=3, Fields=Array([field])),
    )


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _forbid_analysis(monkeypatch, pipeline):
    def fail(*args):
        raise AssertionError("analiz çalışmamalı")

    monkeypatch.setattr(pipeline._analysis_service, "analyze", fail)


def _after_apply(monkeypatch, pipeline, action):
    apply = pipeline._engine.apply

    def apply_then_act(*args):
        return action(apply(*args))

    monkeypatch.setattr(pipeline._engine, "apply", apply_then_act)


def _assert_preserved(outcome, source, output, reason):
    assert outcome.original_preserved_reason == reason
    assert _sha256(output) == _sha256(source)
    assert outcome.output_size_bytes == source.stat().st_size
    assert outcome.saved_bytes == 0
    assert outcome.changed_image_count == 0
    assert not outcome.rasterized


def test_image_pdf_is_compressed(tmp_path, pipeline, output):
    source = _image_pdf(tmp_path / "source.pdf")
    before = _sha256(source)

    outcome = pipeline.compress(source, output, BALANCED)

    assert _sha256(source) == before
    assert not outcome.original_preserved
    assert outcome.source_path == source
    assert outcome.output_path == output
    assert outcome.original_size_bytes == source.stat().st_size
    assert outcome.output_size_bytes == output.stat().st_size
    assert outcome.output_size_bytes < outcome.original_size_bytes
    assert outcome.page_count == 1
    assert outcome.profile == CompressionProfile.BALANCED
    assert outcome.attempt_count == 1
    assert outcome.changed_image_count == 1
    assert outcome.target_reached is None
    assert outcome.elapsed_seconds > 0
    assert [path.name for path in output.parent.iterdir()] == ["output.pdf"]


def test_optimized_text_pdf_is_preserved(tmp_path, pipeline, output):
    source = _text_pdf(tmp_path / "source.pdf")
    before = _sha256(source)

    outcome = pipeline.compress(source, output, BALANCED)

    _assert_preserved(
        outcome,
        source,
        output,
        OriginalPreservedReason.NO_SIGNIFICANT_GAIN,
    )
    assert _sha256(source) == before
    assert outcome.attempt_count == 1

    with pikepdf.open(output) as pdf:
        assert pdf.pages[0].obj.Contents.read_bytes() == TEXT


def test_larger_candidate_is_discarded(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")

    def grow(result):
        with open(result.output_path, "ab") as candidate:
            candidate.write(bytes(source.stat().st_size))

        return replace(
            result,
            output_size_bytes=result.output_path.stat().st_size,
        )

    _after_apply(monkeypatch, pipeline, grow)

    outcome = pipeline.compress(source, output, BALANCED)

    _assert_preserved(
        outcome,
        source,
        output,
        OriginalPreservedReason.NO_SIGNIFICANT_GAIN,
    )


def test_invalid_candidate_preserves_original(
    tmp_path,
    monkeypatch,
    caplog,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")
    monkeypatch.setattr(
        pikepdf.Pdf,
        "save",
        lambda pdf, path, **options: path.write_bytes(b"pdf degil"),
    )

    with caplog.at_level(logging.WARNING):
        outcome = pipeline.compress(source, output, BALANCED)

    _assert_preserved(
        outcome,
        source,
        output,
        OriginalPreservedReason.NO_VALID_CANDIDATE,
    )
    assert outcome.attempt_count == 1
    assert "adayı reddedildi" in caplog.text


@pytest.mark.parametrize(
    "error",
    [
        OSError(errno.ENOSPC, "disk dolu"),
        PermissionError(errno.EACCES, "kilitli"),
        CompressionError(CompressionErrorReason.DISK_FULL, "disk dolu"),
    ],
    ids=["disk", "permission", "compression_error"],
)
def test_resource_errors_are_not_swallowed(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
    error,
):
    source = _image_pdf(tmp_path / "source.pdf")

    def fail(*args, **options):
        raise error

    monkeypatch.setattr(pikepdf.Pdf, "save", fail)

    with pytest.raises(type(error)) as raised:
        pipeline.compress(source, output, BALANCED)

    assert raised.value is error
    assert not output.exists()


@pytest.mark.parametrize("extra", [0, 1], ids=["equal", "below"])
def test_source_within_target_is_published_without_compression(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
    extra,
):
    source = _image_pdf(tmp_path / "source.pdf")
    target = source.stat().st_size + extra
    _forbid_analysis(monkeypatch, pipeline)

    outcome = pipeline.compress(
        source,
        output,
        replace(BALANCED, target_size_bytes=target),
    )

    _assert_preserved(
        outcome,
        source,
        output,
        OriginalPreservedReason.ALREADY_WITHIN_TARGET,
    )
    assert outcome.attempt_count == 0
    assert outcome.target_reached is True
    assert outcome.page_count == 1


@pytest.mark.parametrize("reachable", [True, False])
def test_target_result_is_reported(tmp_path, pipeline, output, reachable):
    source = _image_pdf(tmp_path / "source.pdf")
    target = source.stat().st_size - 1 if reachable else 1_000

    outcome = pipeline.compress(
        source,
        output,
        replace(BALANCED, target_size_bytes=target),
    )

    assert not outcome.original_preserved
    assert outcome.target_reached is reachable
    assert outcome.target_excess_bytes == (
        0 if reachable else output.stat().st_size - target
    )


@pytest.mark.parametrize("target", [None, 10**9])
def test_existing_output_is_rejected_before_analysis(
    tmp_path,
    monkeypatch,
    pipeline,
    target,
):
    source = _image_pdf(tmp_path / "source.pdf")
    output = tmp_path / "output.pdf"
    output.write_bytes(b"mevcut")
    _forbid_analysis(monkeypatch, pipeline)

    with pytest.raises(FileExistsError, match="zaten var"):
        pipeline.compress(
            source,
            output,
            replace(BALANCED, target_size_bytes=target),
        )

    assert output.read_bytes() == b"mevcut"


def test_output_created_during_processing_is_not_overwritten(
    tmp_path,
    monkeypatch,
    pipeline,
):
    source = _image_pdf(tmp_path / "source.pdf")
    output = tmp_path / "output.pdf"

    def create_target(result):
        output.write_bytes(b"araya giren")

        return result

    _after_apply(monkeypatch, pipeline, create_target)

    with pytest.raises(FileExistsError, match="zaten var"):
        pipeline.compress(source, output, BALANCED)

    assert output.read_bytes() == b"araya giren"
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "output.pdf",
        "source.pdf",
        "temp",
    ]


def _same_path(source, output):
    return source


def _hard_link(source, output):
    os.link(source, output)

    return output


def _symbolic_link(source, output):
    try:
        output.symlink_to(source)
    except OSError:
        pytest.skip("sembolik bağ oluşturma izni yok")

    return output


@pytest.mark.parametrize(
    "make_output",
    [_same_path, _hard_link, _symbolic_link],
)
def test_source_cannot_be_the_output(
    tmp_path,
    monkeypatch,
    pipeline,
    make_output,
):
    source = _image_pdf(tmp_path / "source.pdf")
    before = _sha256(source)
    output = make_output(source, tmp_path / "link.pdf")
    _forbid_analysis(monkeypatch, pipeline)

    with pytest.raises(ValueError, match="üzerine"):
        pipeline.compress(source, output, BALANCED)

    assert _sha256(source) == before


@pytest.mark.parametrize(
    ("source_name", "output_name", "error", "message"),
    [
        ("source.pdf", "output.txt", ValueError, "Çıktı dosyası PDF"),
        ("source.txt", "output.pdf", ValueError, "Kaynak dosya PDF"),
        ("yok.pdf", "output.pdf", FileNotFoundError, "bulunamadı"),
    ],
)
def test_invalid_paths_are_rejected(
    tmp_path,
    monkeypatch,
    pipeline,
    source_name,
    output_name,
    error,
    message,
):
    _text_pdf(tmp_path / "source.pdf")
    _text_pdf(tmp_path / "source.txt")
    _forbid_analysis(monkeypatch, pipeline)

    with pytest.raises(error, match=message):
        pipeline.compress(
            tmp_path / source_name,
            tmp_path / output_name,
            BALANCED,
        )

    assert not (tmp_path / output_name).exists()


def _encrypted(password):
    return lambda path: _text_pdf(
        path,
        encryption=pikepdf.Encryption(owner="sahip", user=password),
    )


def _truncated(fraction):
    def create(path):
        _text_pdf(path, pages=3)
        data = path.read_bytes()
        path.write_bytes(data[: int(len(data) * fraction)])

    return create


def _raw(data):
    return lambda path: path.write_bytes(data)


NO_PAGES = (
    b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n"
    b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
)


@pytest.mark.parametrize(
    ("create", "reason", "message"),
    [
        (
            _encrypted(""),
            CompressionErrorReason.SOURCE_ENCRYPTED,
            "Şifreli",
        ),
        (
            _encrypted("parola"),
            CompressionErrorReason.SOURCE_ENCRYPTED,
            "Şifreli",
        ),
        (_signed_pdf, CompressionErrorReason.SOURCE_SIGNED, "imzalı"),
        (_raw(b""), CompressionErrorReason.SOURCE_CORRUPT, "hasarlı"),
        (_raw(b"pdf degil"), CompressionErrorReason.SOURCE_CORRUPT, "hasarlı"),
        (_raw(b"%PDF-1.7\n"), CompressionErrorReason.SOURCE_CORRUPT, "hasarlı"),
        (_raw(NO_PAGES), CompressionErrorReason.SOURCE_CORRUPT, "hasarlı"),
        (_truncated(0.6), CompressionErrorReason.SOURCE_CORRUPT, "hasarlı"),
    ],
    ids=[
        "empty_password",
        "password",
        "signed",
        "empty_file",
        "garbage",
        "header_only",
        "no_pages",
        "truncated",
    ],
)
@pytest.mark.parametrize("target", [None, 10**9], ids=["no_target", "within"])
def test_unusable_source_is_rejected_without_output(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
    create,
    reason,
    message,
    target,
):
    source = tmp_path / "source.pdf"
    create(source)
    before = _sha256(source)
    _forbid_analysis(monkeypatch, pipeline)

    with pytest.raises(SourceRejectedError, match=message) as error:
        pipeline.compress(
            source,
            output,
            replace(BALANCED, target_size_bytes=target),
        )

    assert error.value.reason == reason
    assert str(tmp_path) not in str(error.value)
    assert _sha256(source) == before
    assert not output.parent.exists()


def test_damage_found_during_analysis_is_reported_as_corrupt(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")

    def fail(*args):
        raise pikepdf.PdfError("yapay")

    monkeypatch.setattr(pipeline._analysis_service, "analyze", fail)

    with pytest.raises(SourceRejectedError) as error:
        pipeline.compress(source, output, BALANCED)

    assert error.value.reason == CompressionErrorReason.SOURCE_CORRUPT
    assert not output.parent.exists()


def _append(source):
    with open(source, "ab") as stream:
        stream.write(b"\n")


def _touch(source):
    status = source.stat()
    os.utime(source, ns=(status.st_atime_ns, status.st_mtime_ns + 10**9))


@pytest.mark.parametrize("change", [_append, _touch, os.remove])
@pytest.mark.parametrize(
    "create",
    [_image_pdf, _text_pdf],
    ids=["candidate", "original"],
)
def test_source_changed_during_processing_leaves_no_output(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
    create,
    change,
):
    source = create(tmp_path / "source.pdf")

    def change_source(result):
        change(source)

        return result

    _after_apply(monkeypatch, pipeline, change_source)

    with pytest.raises(CompressionError, match="değişti") as error:
        pipeline.compress(source, output, BALANCED)

    assert error.value.reason == CompressionErrorReason.SOURCE_CHANGED
    assert not output.exists()


def test_source_changed_during_publish_does_not_reach_output(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
):
    source = _text_pdf(tmp_path / "source.pdf")
    before = _sha256(source)
    publish = pipeline._publisher.publish

    def change_then_publish(candidate, target):
        _append(source)
        publish(candidate, target)

    monkeypatch.setattr(pipeline._publisher, "publish", change_then_publish)

    pipeline.compress(source, output, BALANCED)

    assert _sha256(output) == before


def _spy_attempts(monkeypatch, pipeline):
    """Motorun her denemede aldığı (kaynak, aday, plan) üçlüleri."""
    attempts = []
    apply = pipeline._engine.apply

    def record(source, candidate, plan, *args):
        attempts.append((source, candidate, plan))

        return apply(source, candidate, plan, *args)

    monkeypatch.setattr(pipeline._engine, "apply", record)

    return attempts


def _reference_sizes(tmp_path, source):
    """Profil ayarının ve tabanın çıktı boyutları."""
    pipeline = PdfCompressionPipeline()
    lightest = pipeline.compress(source, tmp_path / "lightest.pdf", BALANCED)
    floor = pipeline.compress(
        source,
        tmp_path / "floor.pdf",
        replace(BALANCED, target_size_bytes=1),
    )

    return lightest.output_size_bytes, floor.output_size_bytes


def _between(low, high, fraction):
    return low + round((high - low) * fraction)


def test_target_is_reached_by_the_first_attempt(tmp_path, pipeline, output):
    source = _image_pdf(tmp_path / "source.pdf")
    target = source.stat().st_size - 1

    outcome = pipeline.compress(
        source,
        output,
        replace(BALANCED, target_size_bytes=target),
    )

    assert outcome.attempt_count == 1
    assert outcome.target_reached is True
    assert outcome.target_excess_bytes == 0
    assert not outcome.floor_reached


@pytest.mark.parametrize("fraction", [0.15, 0.5, 0.85])
@pytest.mark.parametrize(
    ("images", "text_pages"),
    [(1, 0), (4, 0), (2, 6)],
    ids=["single_image", "image_heavy", "mixed"],
)
def test_intermediate_target_is_reached_within_the_floors(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
    images,
    text_pages,
    fraction,
):
    source = _mixed_pdf(tmp_path / "source.pdf", images, text_pages)
    before = _sha256(source)
    lightest, floor = _reference_sizes(tmp_path, source)
    target = _between(floor, lightest, fraction)
    attempts = _spy_attempts(monkeypatch, pipeline)

    outcome = pipeline.compress(
        source,
        output,
        replace(BALANCED, target_size_bytes=target),
    )

    assert outcome.target_reached is True
    assert outcome.output_size_bytes == output.stat().st_size <= target
    assert outcome.attempt_count == len(attempts) <= 5
    assert not outcome.floor_reached
    assert outcome.changed_image_count == images
    assert _sha256(source) == before
    assert {attempt[0] for attempt in attempts} == {source}
    assert len({attempt[2] for attempt in attempts}) == len(attempts)

    for _, _, plan in attempts:
        for image in plan.images:
            # 150 punto genişlikte 96 DPI = 200 piksel.
            assert image.target_width_px >= 200
            assert image.target_quality >= 60

    with pikepdf.open(output) as pdf:
        assert len(pdf.pages) == images + text_pages


def test_analysis_runs_once_and_only_one_candidate_is_kept(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")
    lightest, floor = _reference_sizes(tmp_path, source)
    analyses = []
    analyze = pipeline._analysis_service.analyze
    publish = pipeline._publisher.publish
    kept = []

    def counted(*args):
        analyses.append(args)

        return analyze(*args)

    def list_then_publish(candidate, target):
        kept.extend(candidate.parent.iterdir())
        publish(candidate, target)

    monkeypatch.setattr(pipeline._analysis_service, "analyze", counted)
    monkeypatch.setattr(pipeline._publisher, "publish", list_then_publish)
    attempts = _spy_attempts(monkeypatch, pipeline)

    outcome = pipeline.compress(
        source,
        output,
        replace(BALANCED, target_size_bytes=_between(floor, lightest, 0.5)),
    )

    assert outcome.attempt_count > 1
    assert len(analyses) == 1
    assert len({attempt[1] for attempt in attempts}) == len(attempts)
    assert len(kept) == 1
    assert _sha256(output) != _sha256(source)


def test_unreachable_target_offers_the_smallest_candidate(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")
    attempts = _spy_attempts(monkeypatch, pipeline)

    outcome = pipeline.compress(
        source,
        output,
        replace(BALANCED, target_size_bytes=1_000),
    )

    image = attempts[-1][2].images[0]
    assert (image.target_width_px, image.target_quality) == (200, 60)
    assert outcome.attempt_count == 1
    assert not outcome.original_preserved
    assert outcome.target_reached is False
    assert outcome.target_excess_bytes == output.stat().st_size - 1_000
    assert outcome.floor_reached


def test_custom_quality_is_kept_while_searching(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")
    options = PdfCompressionOptions(
        profile=CompressionProfile.CUSTOM,
        min_dpi=72,
        max_dpi=200,
        image_quality=83,
        target_size_bytes=1_000,
    )
    attempts = _spy_attempts(monkeypatch, pipeline)

    outcome = pipeline.compress(source, output, options)

    images = [plan.images[0] for _, _, plan in attempts]
    assert {image.target_quality for image in images} == {83}
    assert min(image.target_width_px for image in images) == 150
    assert outcome.floor_reached


def test_custom_quality_is_lowered_with_permission(
    tmp_path, monkeypatch, pipeline, output
):
    source = _image_pdf(tmp_path / "source.pdf")
    options = PdfCompressionOptions(
        profile=CompressionProfile.CUSTOM,
        min_dpi=72,
        max_dpi=200,
        image_quality=83,
        target_size_bytes=1_000,
        allow_quality_reduction=True,
    )
    attempts = _spy_attempts(monkeypatch, pipeline)

    pipeline.compress(source, output, options)

    assert (
        min(plan.images[0].target_quality for _, _, plan in attempts)
        == STRONG_QUALITY_FLOOR
    )


def test_kept_images_are_reported_with_their_reason(
    tmp_path, pipeline, output
):
    """288 DPI, kalite 95 görseller; yalnızca sonuncusu sınırları aşıyor."""
    source = _mixed_pdf(tmp_path / "source.pdf", images=3)

    with pikepdf.open(source, allow_overwriting_input=True) as pdf:
        for page in pdf.pages[:2]:
            image = page.obj.Resources.XObject.Im1
            buffer = BytesIO()
            Image.open(BytesIO(image.read_raw_bytes())).save(
                buffer, format="JPEG", quality=40
            )
            image.write(buffer.getvalue(), filter=Name.DCTDecode)

        # Aynı yoğunlukta, daha geniş yerleştirilen görsel 72 DPI olur.
        for page in pdf.pages[:2]:
            page.obj.Contents = pdf.make_stream(
                b"q 600 0 0 400 5 5 cm /Im1 Do Q"
            )

        pdf.save(source)

    outcome = pipeline.compress(source, output, BALANCED)

    assert outcome.changed_image_count == 1
    assert outcome.skipped_image_count == 2
    assert outcome.within_limits_image_count == 2
    assert outcome.no_gain_image_count == 0


def test_incompressible_text_pdf_reports_the_missed_target(
    tmp_path,
    pipeline,
    output,
):
    source = _text_pdf(tmp_path / "source.pdf", pages=5)
    target = source.stat().st_size // 2

    outcome = pipeline.compress(
        source,
        output,
        replace(BALANCED, target_size_bytes=target),
    )

    _assert_preserved(
        outcome,
        source,
        output,
        OriginalPreservedReason.NO_SIGNIFICANT_GAIN,
    )
    assert outcome.attempt_count == 1
    assert outcome.floor_reached
    assert outcome.target_reached is False
    assert outcome.target_excess_bytes == source.stat().st_size - target


def test_failed_intermediate_attempt_does_not_end_the_search(
    tmp_path,
    monkeypatch,
    caplog,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")
    lightest, floor = _reference_sizes(tmp_path, source)
    target = _between(floor, lightest, 0.5)
    validate = pipeline._engine._validator.validate_structure
    calls = []

    def fail_first(*args):
        calls.append(args)

        if len(calls) == 1:
            raise CompressionError(
                CompressionErrorReason.OUTPUT_INVALID,
                "yapay",
            )

        validate(*args)

    monkeypatch.setattr(
        pipeline._engine._validator,
        "validate_structure",
        fail_first,
    )

    with caplog.at_level(logging.WARNING):
        outcome = pipeline.compress(
            source,
            output,
            replace(BALANCED, target_size_bytes=target),
        )

    assert outcome.attempt_count == len(calls) > 1
    assert outcome.target_reached is True
    assert "adayı reddedildi" in caplog.text


def test_search_without_any_valid_candidate_preserves_original(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")
    monkeypatch.setattr(
        pikepdf.Pdf,
        "save",
        lambda pdf, path, **options: path.write_bytes(b"pdf degil"),
    )

    outcome = pipeline.compress(
        source,
        output,
        replace(BALANCED, target_size_bytes=source.stat().st_size // 2),
    )

    _assert_preserved(
        outcome,
        source,
        output,
        OriginalPreservedReason.NO_VALID_CANDIDATE,
    )
    assert 1 <= outcome.attempt_count <= 5
    assert not outcome.floor_reached


def test_source_changed_between_attempts_stops_the_search(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")
    lightest, floor = _reference_sizes(tmp_path, source)
    calls = []

    def change_source(result):
        calls.append(result)
        _touch(source)

        return result

    _after_apply(monkeypatch, pipeline, change_source)

    with pytest.raises(CompressionError) as error:
        pipeline.compress(
            source,
            output,
            replace(BALANCED, target_size_bytes=_between(floor, lightest, 0.5)),
        )

    assert error.value.reason == CompressionErrorReason.SOURCE_CHANGED
    assert len(calls) == 1
    assert not output.exists()


class _CancelAtCheck(CancellationToken):
    """İstenen sıradaki denetimde kendini iptal eder."""

    def __init__(self, check=None):
        super().__init__()
        self.checks = 0
        self._cancel_at = check

    def raise_if_cancelled(self):
        self.checks += 1

        if self.checks == self._cancel_at:
            self.cancel()

        super().raise_if_cancelled()


@pytest.mark.parametrize("target_fraction", [None, 0.5])
def test_cancel_at_any_checkpoint_leaves_nothing(
    tmp_path,
    pipeline,
    output,
    temp_root,
    target_fraction,
):
    source = _mixed_pdf(tmp_path / "source.pdf", images=2, text_pages=1)
    before = _sha256(source)
    options = BALANCED

    if target_fraction is not None:
        lightest, floor = _reference_sizes(tmp_path, source)
        options = replace(
            options,
            target_size_bytes=_between(floor, lightest, target_fraction),
        )

    counter = _CancelAtCheck()
    pipeline.compress(source, tmp_path / "counted.pdf", options, counter)
    # Analiz, motor, doğrulayıcı ve yayın öncesi denetimlerin her biri;
    # aramada çok denetim olduğu için seyrek örneklenir.
    stride = 1 if target_fraction is None else 7
    checks = [*range(1, counter.checks, stride), counter.checks]

    for check in checks:
        with pytest.raises(CompressionCancelled):
            pipeline.compress(
                source,
                output,
                options,
                _CancelAtCheck(check),
            )

        assert not output.parent.exists(), check
        assert list(temp_root.iterdir()) == [], check

    assert _sha256(source) == before


def _cancel_on_call(monkeypatch, owner, name, token):
    """owner.name ilk çağrıldığında iptal eder; çağrıları döner."""
    original = getattr(owner, name)
    calls = []

    def cancel_then_call(*args, **kwargs):
        calls.append(args)
        token.cancel()

        return original(*args, **kwargs)

    monkeypatch.setattr(owner, name, cancel_then_call)

    return calls


@pytest.mark.parametrize(
    ("stage", "name"),
    [
        (lambda pipeline: PdfImageUsage, "add_page"),
        (lambda pipeline: pipeline._analysis_service, "_analyze_image"),
        (lambda pipeline: pipeline._analysis_service, "_referenced_objects"),
        (lambda pipeline: pipeline._estimator, "estimate"),
        (lambda pipeline: pipeline._engine, "_prepare_image"),
        (lambda pipeline: pikepdf.Pdf, "save"),
        (lambda pipeline: pipeline._engine._validator, "_compare_values"),
        (lambda pipeline: pipeline._engine, "apply"),
    ],
    ids=[
        "page_usage",
        "image_analysis",
        "stream_measurement",
        "preview",
        "image",
        "save",
        "validation",
        "between_attempts",
    ],
)
def test_cancel_stops_the_running_stage(
    tmp_path,
    monkeypatch,
    caplog,
    pipeline,
    output,
    stage,
    name,
):
    source = _mixed_pdf(tmp_path / "source.pdf", images=3)
    lightest, floor = _reference_sizes(tmp_path, source)
    token = CancellationToken()
    calls = _cancel_on_call(monkeypatch, stage(pipeline), name, token)

    with pytest.raises(CompressionCancelled), caplog.at_level(logging.WARNING):
        pipeline.compress(
            source,
            output,
            replace(BALANCED, target_size_bytes=_between(floor, lightest, 0.5)),
            token,
        )

    # İptalden sonra aynı aşamanın sıradaki işi başlamaz ve iptal,
    # geçersiz aday sayılmaz.
    assert len(calls) == 1
    assert "reddedildi" not in caplog.text
    assert not output.parent.exists()


def test_cancel_before_start_does_no_work(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")
    token = CancellationToken()
    token.cancel()
    _forbid_analysis(monkeypatch, pipeline)

    with pytest.raises(CompressionCancelled):
        pipeline.compress(source, output, BALANCED, token)

    assert not output.parent.exists()


def test_cancel_before_publishing_the_original(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
):
    source = _text_pdf(tmp_path / "source.pdf")
    token = CancellationToken()
    calls = _cancel_on_call(monkeypatch, shutil, "copyfile", token)

    with pytest.raises(CompressionCancelled):
        pipeline.compress(source, output, BALANCED, token)

    assert len(calls) == 1
    assert not output.parent.exists()


def test_cancel_after_publishing_started_completes_the_output(
    tmp_path,
    monkeypatch,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")
    token = CancellationToken()
    calls = _cancel_on_call(monkeypatch, pipeline._publisher, "_move", token)

    outcome = pipeline.compress(source, output, BALANCED, token)

    assert len(calls) == 1
    assert token.is_cancelled
    assert outcome.output_size_bytes == output.stat().st_size
    assert [path.name for path in output.parent.iterdir()] == ["output.pdf"]


def test_cancelled_engine_removes_its_candidate(
    tmp_path,
    monkeypatch,
    pipeline,
):
    source = _image_pdf(tmp_path / "source.pdf")
    analysis = pipeline._analysis_service.analyze(source)
    plan = pipeline._planner.create_plan(analysis, BALANCED)
    token = CancellationToken()
    calls = _cancel_on_call(
        monkeypatch,
        pipeline._engine._validator,
        "_compare_documents",
        token,
    )
    candidate = tmp_path / "candidate.pdf"

    with pytest.raises(CompressionCancelled):
        pipeline._engine.apply(source, candidate, plan, token)

    assert len(calls) == 1
    assert not candidate.exists()


def test_progress_never_goes_back_across_search_and_raster(
    tmp_path,
    pipeline,
    output,
):
    source = _image_pdf(tmp_path / "source.pdf")
    reports = []

    outcome = pipeline.compress(
        source,
        output,
        replace(
            BALANCED,
            target_size_bytes=1000,
            allow_raster_fallback=True,
        ),
        progress=lambda stage, ratio, attempt: reports.append(
            (stage, ratio, attempt)
        ),
    )

    ratios = [ratio for _, ratio, _ in reports]
    attempts = [attempt for _, _, attempt in reports if attempt]
    stages = {stage for stage, _, _ in reports}
    assert ratios == sorted(ratios)
    assert ratios[-1] < 1
    assert reports[-1][0] is CompressionStage.PUBLISHING
    assert attempts == sorted(attempts)
    assert outcome.attempt_count > 1
    assert {
        CompressionStage.ANALYZING,
        CompressionStage.COMPRESSING,
        CompressionStage.RASTERIZING,
    } <= stages


def test_progress_tracker_clamps_backward_and_overflow_ratios():
    seen = []
    tracker = ProgressTracker(
        lambda stage, ratio, attempt: seen.append(ratio)
    )

    tracker.report(CompressionStage.ANALYZING, 0.4)
    tracker.report(CompressionStage.COMPRESSING, 0.2)
    step = tracker.step(0.1)
    step(CompressionStage.COMPRESSING, 1.0)
    tracker.report(CompressionStage.PUBLISHING, 2.0)

    assert seen == [0.4, 0.4, 0.4, 1.0]


@pytest.mark.parametrize(
    ("create", "reason"),
    [
        (_encrypted("parola"), CompressionErrorReason.SOURCE_ENCRYPTED),
        (_signed_pdf, CompressionErrorReason.SOURCE_SIGNED),
        (_raw(b"pdf degil"), CompressionErrorReason.SOURCE_CORRUPT),
    ],
    ids=["encrypted", "signed", "corrupt"],
)
def test_analyze_rejects_what_compress_rejects(
    tmp_path,
    monkeypatch,
    pipeline,
    create,
    reason,
):
    source = tmp_path / "source.pdf"
    create(source)
    _forbid_analysis(monkeypatch, pipeline)

    with pytest.raises(SourceRejectedError) as error:
        pipeline.analyze(source)

    assert error.value.reason == reason


def test_forecast_reuses_the_analysis(tmp_path, monkeypatch, pipeline):
    source = _image_pdf(tmp_path / "source.pdf")
    size = source.stat().st_size
    analysis = pipeline.analyze(source)
    _forbid_analysis(monkeypatch, pipeline)
    source.unlink()

    plain = pipeline.forecast(analysis, BALANCED)
    targeted = pipeline.forecast(
        analysis,
        replace(BALANCED, target_size_bytes=size),
    )

    assert plain.analysis is analysis
    assert plain.reachability is None
    assert targeted.estimate == plain.estimate
    assert targeted.reachability is TargetReachability.ALREADY_MET


def test_forecast_reports_the_smallest_reachable_size(tmp_path, pipeline):
    analysis = pipeline.analyze(_photo_pdf(tmp_path / "source.pdf"))
    options = PdfCompressionOptions(
        profile=CompressionProfile.CUSTOM,
        min_dpi=150,
        max_dpi=200,
        image_quality=90,
    )
    target = replace(options, target_size_bytes=1_000)

    plain = pipeline.forecast(analysis, options)
    kept = pipeline.forecast(analysis, target)
    lowered = pipeline.forecast(
        analysis, replace(target, allow_quality_reduction=True)
    )

    assert plain.smallest is None
    assert kept.reachability is TargetReachability.UNLIKELY
    assert (
        lowered.smallest.estimated_midpoint_bytes
        < kept.smallest.estimated_midpoint_bytes
        < kept.estimate.estimated_midpoint_bytes
    )


def _photo_pdf(path):
    """Üç fotoğraf benzeri JPEG (kalite 95, yaklaşık 230 DPI)."""
    width, height = 1600, 1100
    rng = random.Random(0)

    with pikepdf.new() as pdf:
        images, content = Dictionary(), b""

        for index in range(3):
            small = Image.frombytes(
                "RGB",
                (width // 8, height // 8),
                rng.randbytes((width // 8) * (height // 8) * 3),
            )
            buffer = BytesIO()
            Image.blend(
                small.resize((width, height), Image.Resampling.BICUBIC),
                Image.effect_noise((width, height), 14).convert("RGB"),
                0.08,
            ).filter(ImageFilter.GaussianBlur(0.8)).save(
                buffer,
                format="JPEG",
                quality=95,
            )
            image = Stream(pdf, buffer.getvalue())
            image.Type = Name.XObject
            image.Subtype = Name.Image
            image.Width = width
            image.Height = height
            image.ColorSpace = Name.DeviceRGB
            image.BitsPerComponent = 8
            image.Filter = Name.DCTDecode
            images[f"/Im{index}"] = pdf.make_indirect(image)
            content += (
                f"q 500 0 0 350 30 {40 + index * 380} cm /Im{index} Do Q\n"
            ).encode()

        page = pdf.add_blank_page(page_size=(560, 1180))
        page.obj.Resources = Dictionary(XObject=images)
        page.obj.Contents = pdf.make_stream(content)
        pdf.save(path)

    return path


def test_stronger_profiles_compress_photos_more(tmp_path, pipeline):
    source = _photo_pdf(tmp_path / "source.pdf")
    size = source.stat().st_size
    outcomes = {
        profile: pipeline.compress(
            source,
            tmp_path / f"{profile.value}.pdf",
            get_preset_options(profile),
        )
        for profile in (
            CompressionProfile.LIGHT,
            CompressionProfile.BALANCED,
            CompressionProfile.STRONG,
        )
    }
    light, balanced, strong = (
        outcome.output_size_bytes for outcome in outcomes.values()
    )

    # Hafif seviyenin kalite payı içindeki JPEG yeniden kodlanmaz.
    assert light <= size
    assert balanced < light
    assert balanced <= size * 0.60
    assert strong < balanced
    assert strong <= size * 0.50
    assert all(outcome.page_count == 1 for outcome in outcomes.values())


@pytest.mark.parametrize(
    "profile",
    [CompressionProfile.LIGHT, CompressionProfile.STRONG],
    ids=lambda profile: profile.value,
)
def test_text_pdf_never_grows(tmp_path, pipeline, output, profile):
    source = _text_pdf(tmp_path / "source.pdf")

    pipeline.compress(source, output, get_preset_options(profile))

    assert _sha256(output) == _sha256(source)


# ----------------------------------------------------------------------
# Renk dönüşümü
# ----------------------------------------------------------------------

GRAY = replace(BALANCED, color_mode=ColorMode.GRAYSCALE)


def _colored_pdf(path):
    """Küçültülecek bir şeyi kalmamış, renkli bir sayfa."""
    with pikepdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(200, 200))
        page.obj.Contents = pdf.make_stream(b"1 0 0 rg 20 20 160 160 re f")
        pdf.save(
            path,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
        )

    return path


def _content(path):
    with pikepdf.open(path) as pdf:
        return pdf.pages[0].Contents.read_bytes()


def test_colors_are_converted_before_compression(tmp_path, pipeline, output):
    source = _image_pdf(tmp_path / "source.pdf")
    before = _sha256(source)
    stages = []

    outcome = pipeline.compress(
        source,
        output,
        GRAY,
        progress=lambda stage, ratio, attempt: stages.append((stage, ratio)),
    )

    assert _sha256(source) == before
    assert outcome.conversion.changed
    assert outcome.conversion.original_color_pages == 0
    assert outcome.original_size_bytes == source.stat().st_size
    assert outcome.output_size_bytes == output.stat().st_size
    assert outcome.changed_image_count == 1
    assert stages[0][0] == CompressionStage.CONVERTING_COLORS
    assert [ratio for _, ratio in stages] == sorted(
        ratio for _, ratio in stages
    )

    with pikepdf.open(output) as pdf:
        image = pdf.pages[0].Resources.XObject.Im1

        assert image.ColorSpace == Name.DeviceGray


def test_converted_document_is_published_without_further_gain(
    tmp_path, pipeline, output
):
    source = _colored_pdf(tmp_path / "source.pdf")

    outcome = pipeline.compress(source, output, GRAY)

    assert outcome.conversion.changed
    assert not outcome.original_preserved
    assert b" g" in _content(output)
    assert b"rg" not in _content(output)


def test_target_met_by_the_conversion_needs_no_attempt(
    tmp_path, pipeline, output, monkeypatch
):
    source = _image_pdf(tmp_path / "source.pdf")
    target = source.stat().st_size - 1024
    _forbid_analysis(monkeypatch, pipeline)

    outcome = pipeline.compress(
        source, output, replace(GRAY, target_size_bytes=target)
    )

    assert outcome.output_size_bytes <= target
    assert outcome.attempt_count == 0
    assert outcome.conversion.changed


def test_document_without_color_is_compressed_as_usual(
    tmp_path, pipeline, output
):
    source = _text_pdf(tmp_path / "source.pdf")

    outcome = pipeline.compress(source, output, GRAY)

    assert not outcome.conversion.changed
    _assert_preserved(
        outcome, source, output, outcome.original_preserved_reason
    )


def test_rejected_conversion_keeps_the_colors(
    tmp_path, pipeline, output, monkeypatch
):
    def reject(*args):
        raise CompressionError(
            CompressionErrorReason.OUTPUT_INVALID, "bozuk dönüşüm"
        )

    source = _colored_pdf(tmp_path / "source.pdf")
    monkeypatch.setattr(pipeline._validator, "validate_recolored", reject)

    outcome = pipeline.compress(source, output, GRAY)

    assert not outcome.conversion.changed
    assert outcome.conversion.original_color_pages == 1
    assert _content(output) == _content(source)


@pytest.mark.parametrize("call", [1, 3, 6])
def test_cancelled_conversion_leaves_nothing(
    tmp_path, pipeline, output, call
):
    source = _colored_pdf(tmp_path / "source.pdf")
    before = _sha256(source)

    with pytest.raises(CompressionCancelled):
        pipeline.compress(source, output, GRAY, _CancelAtCheck(call))

    assert _sha256(source) == before
    assert not output.exists()


def test_signed_source_is_not_converted(tmp_path, pipeline, output):
    source = _signed_pdf(tmp_path / "source.pdf")

    for run in (
        lambda: pipeline.compress(source, output, GRAY),
        lambda: pipeline.analyze(source, color_mode=ColorMode.GRAYSCALE),
    ):
        with pytest.raises(CompressionError) as error:
            run()

        assert error.value.reason == CompressionErrorReason.SOURCE_SIGNED

    assert not output.exists()


def test_forecast_measures_the_converted_copy(tmp_path, pipeline, output):
    source = _image_pdf(tmp_path / "source.pdf")
    size = source.stat().st_size

    analysis = pipeline.analyze(source, color_mode=ColorMode.GRAYSCALE)
    forecast = pipeline.forecast(analysis, GRAY)
    outcome = pipeline.compress(source, output, GRAY)

    assert analysis.source_path == source
    assert analysis.conversion.changed
    assert analysis.original_size_bytes == size
    assert forecast.estimate.original_size_bytes == size
    assert (
        forecast.estimate.estimated_min_size_bytes
        <= outcome.output_size_bytes
        <= forecast.estimate.estimated_max_size_bytes
    )
