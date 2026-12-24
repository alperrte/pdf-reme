import errno
import hashlib
import random
import tempfile
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pikepdf
import pytest
from pikepdf import Dictionary, Name, Stream
from PIL import Image
from pypdf import PdfReader, PdfWriter
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.application.compression.options import (
    CompressionProfile,
)
from pdf_reme.application.compression.presets import get_preset_options
from pdf_reme.application.compression.progress import CompressionStage
from pdf_reme.application.use_cases.compress_pdf import (
    CompressPdfUseCase,
)
from pdf_reme.infrastructure.database.base import Base
from pdf_reme.infrastructure.database.repositories.document_repository import (
    SQLAlchemyDocumentRepository,
)
from pdf_reme.infrastructure.pdf.pdf_compression_pipeline import (
    PdfCompressionPipeline,
)

BALANCED = get_preset_options(CompressionProfile.BALANCED)
FOREIGN = b"baskasinin dosyasi"


@pytest.fixture(autouse=True)
def temp_root(tmp_path, monkeypatch):
    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))

    yield root

    assert list(root.iterdir()) == []


@pytest.fixture
def env(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
    )()
    repository = SQLAlchemyDocumentRepository(session)
    paths = SimpleNamespace(
        generated_dir=tmp_path / "library" / "generated"
    )
    pipeline = PdfCompressionPipeline()

    yield SimpleNamespace(
        repository=repository,
        paths=paths,
        pipeline=pipeline,
        use_case=CompressPdfUseCase(repository, pipeline, paths),
    )

    session.close()
    engine.dispose()


def create_pdf(path):
    writer = PdfWriter()

    for _ in range(3):
        writer.add_blank_page(
            width=500,
            height=700,
        )

    with path.open("wb") as file:
        writer.write(file)

    return path


def create_image_pdf(path):
    """Görseli yeniden kodlanabilen üç sayfalı PDF."""
    buffer = BytesIO()
    pixels = random.Random(21).randbytes(600 * 400 * 3)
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
        shared = pdf.make_indirect(image)

        for _ in range(3):
            page = pdf.add_blank_page()
            page.obj.Resources = Dictionary(XObject=Dictionary(Im1=shared))
            page.obj.Contents = pdf.make_stream(
                b"q 150 0 0 100 20 400 cm /Im1 Do Q"
            )

        pdf.save(path)

    return path


def library_files(env):
    directory = env.paths.generated_dir

    return sorted(directory.iterdir()) if directory.exists() else []


def assert_nothing_created(env):
    assert library_files(env) == []
    assert env.repository.get_all() == []


@pytest.mark.parametrize(
    "profile",
    list(CompressionProfile),
    ids=lambda profile: profile.value,
)
def test_compression_creates_generated_document(tmp_path, env, profile):
    source = create_image_pdf(tmp_path / "source.pdf")
    original = source.read_bytes()
    options = (
        replace(BALANCED, profile=profile)
        if profile is CompressionProfile.CUSTOM
        else get_preset_options(profile)
    )

    result = env.use_case.execute(source, f"{profile.value}.pdf", options)

    document = result.document
    stored = Path(document.stored_path)
    content = stored.read_bytes()
    assert document.generation_type == f"pdf_compress_{profile.value}"
    assert document.library_section == "generated"
    assert document.display_name == f"{profile.value}.pdf"
    # Kayıt, yayınlanan dosyanın kendisini anlatır.
    assert document.page_count == len(PdfReader(stored).pages) == 3
    assert document.file_size == len(content)
    assert document.sha256 == hashlib.sha256(content).hexdigest()
    assert result.outcome.output_path == stored
    assert result.outcome.output_size_bytes == len(content)
    assert result.outcome.original_size_bytes == len(original)
    assert source.read_bytes() == original
    assert [item.id for item in env.repository.get_all()] == [document.id]


def test_extension_is_added(tmp_path, env):
    source = create_pdf(tmp_path / "source.pdf")

    result = env.use_case.execute(source, "compressed", BALANCED)

    assert result.document.display_name == "compressed.pdf"


def test_same_name_does_not_overwrite(tmp_path, env):
    source = create_pdf(tmp_path / "source.pdf")
    first = env.use_case.execute(source, "compressed.pdf", BALANCED)
    first_bytes = Path(first.document.stored_path).read_bytes()

    second = env.use_case.execute(source, "compressed.pdf", BALANCED)

    assert first.document.stored_path != second.document.stored_path
    assert Path(first.document.stored_path).read_bytes() == first_bytes


@pytest.mark.parametrize(
    ("name", "message"),
    [("../outside.pdf", "klasör yolu"), ("   ", "gereklidir")],
)
def test_invalid_name_is_rejected(tmp_path, env, name, message):
    source = create_pdf(tmp_path / "source.pdf")

    with pytest.raises(ValueError, match=message):
        env.use_case.execute(source, name, BALANCED)

    assert_nothing_created(env)
    assert not (tmp_path / "library" / "outside.pdf").exists()


@pytest.mark.parametrize(
    "stage",
    [
        None,
        CompressionStage.ANALYZING,
        CompressionStage.COMPRESSING,
        CompressionStage.VALIDATING,
        CompressionStage.PUBLISHING,
    ],
    ids=lambda stage: stage.value if stage else "before_start",
)
def test_cancel_creates_no_file_and_no_record(tmp_path, env, stage):
    source = create_image_pdf(tmp_path / "source.pdf")
    original = source.read_bytes()
    token = CancellationToken()
    seen = []

    def progress(current, ratio, attempt):
        seen.append(current)

        if current is stage:
            token.cancel()

    if stage is None:
        token.cancel()

    with pytest.raises(CompressionCancelled):
        env.use_case.execute(source, "iptal", BALANCED, progress, token)

    assert stage is None or stage in seen
    assert_nothing_created(env)
    assert source.read_bytes() == original


def test_progress_reports_real_stages_without_going_back(tmp_path, env):
    source = create_image_pdf(tmp_path / "source.pdf")
    reports = []

    env.use_case.execute(
        source,
        "ilerleme",
        BALANCED,
        lambda stage, ratio, attempt: reports.append((stage, ratio, attempt)),
    )

    ratios = [ratio for _, ratio, _ in reports]
    stages = list(dict.fromkeys(stage for stage, _, _ in reports))
    assert ratios == sorted(ratios)
    assert 0 <= ratios[0] and ratios[-1] <= 1
    assert stages == [
        CompressionStage.ANALYZING,
        CompressionStage.COMPRESSING,
        CompressionStage.VALIDATING,
        CompressionStage.PUBLISHING,
    ]


@pytest.mark.parametrize(
    ("password", "reason"),
    [
        ("parola", CompressionErrorReason.SOURCE_ENCRYPTED),
        (None, CompressionErrorReason.SOURCE_CORRUPT),
    ],
    ids=["encrypted", "corrupt"],
)
def test_rejected_source_leaves_nothing(tmp_path, env, password, reason):
    source = tmp_path / "source.pdf"

    if password is None:
        source.write_bytes(b"%PDF-1.7\nbozuk")
    else:
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        writer.encrypt(password)

        with source.open("wb") as file:
            writer.write(file)

    with pytest.raises(CompressionError) as caught:
        env.use_case.execute(source, "red", BALANCED)

    assert caught.value.reason is reason
    assert_nothing_created(env)


def test_output_taken_during_publish_is_left_untouched(
    tmp_path,
    env,
    monkeypatch,
):
    source = create_image_pdf(tmp_path / "source.pdf")
    foreign = env.paths.generated_dir / "yaris.pdf"
    publisher = env.pipeline._publisher
    move = publisher._move

    def taken_at_the_last_moment(temp, output):
        output.write_bytes(FOREIGN)
        move(temp, output)

    monkeypatch.setattr(publisher, "_move", taken_at_the_last_moment)

    with pytest.raises(FileExistsError):
        env.use_case.execute(source, "yaris", BALANCED)

    assert library_files(env) == [foreign]
    assert foreign.read_bytes() == FOREIGN
    assert env.repository.get_all() == []


def test_failure_before_publish_keeps_a_foreign_file(
    tmp_path,
    env,
    monkeypatch,
):
    source = create_image_pdf(tmp_path / "source.pdf")
    foreign = env.paths.generated_dir / "yabanci.pdf"

    def disk_fills_up(*args, **kwargs):
        foreign.write_bytes(FOREIGN)
        raise OSError(errno.ENOSPC, "disk dolu")

    monkeypatch.setattr(env.pipeline._engine, "apply", disk_fills_up)

    with pytest.raises(OSError, match="disk dolu"):
        env.use_case.execute(source, "yabanci", BALANCED)

    assert library_files(env) == [foreign]
    assert foreign.read_bytes() == FOREIGN
    assert env.repository.get_all() == []


def test_record_failure_removes_only_the_new_output(
    tmp_path,
    env,
    monkeypatch,
):
    source = create_pdf(tmp_path / "source.pdf")
    kept = Path(
        env.use_case.execute(source, "onceki", BALANCED).document.stored_path
    )

    def fail(document):
        raise RuntimeError("veritabanı yazılamadı")

    monkeypatch.setattr(env.repository, "add", fail)

    with pytest.raises(RuntimeError, match="veritabanı"):
        env.use_case.execute(source, "kayitsiz", BALANCED)

    assert library_files(env) == [kept]


def test_failed_cleanup_does_not_hide_the_record_error(
    tmp_path,
    env,
    monkeypatch,
):
    source = create_pdf(tmp_path / "source.pdf")

    def fail(document):
        raise RuntimeError("veritabanı yazılamadı")

    real_unlink = Path.unlink

    def locked(path, missing_ok=False):
        if path.name == "kilitli.pdf":
            raise PermissionError("dosya kilitli")

        real_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(env.repository, "add", fail)
    monkeypatch.setattr(Path, "unlink", locked)

    with pytest.raises(RuntimeError, match="veritabanı"):
        env.use_case.execute(source, "kilitli", BALANCED)
