import errno
import hashlib
import logging
import os
import random
import tempfile
from dataclasses import replace
from io import BytesIO

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, Stream, String
from PIL import Image

from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
    SourceRejectedError,
)
from pdf_reme.application.compression.options import CompressionProfile
from pdf_reme.application.compression.presets import get_preset_options
from pdf_reme.application.compression.selection import (
    OriginalPreservedReason,
)
from pdf_reme.infrastructure.pdf.pdf_compression_pipeline import (
    PdfCompressionPipeline,
)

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

    def apply_then_act(source, candidate, plan):
        return action(apply(source, candidate, plan))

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
