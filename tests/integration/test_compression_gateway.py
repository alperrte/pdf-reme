"""Sıkıştırmanın gateway ve sayfa düzeyi: hata kodları, ilerleme, tahmin,
iptal, çift başlatma, ayarlar ve eski kayıtlar.

Her senaryo, veri klasörü ve QSettings geçici dizine yönlendirilmiş ayrı bir
süreçte, sentetik PDF'lerle çalışır.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

PREAMBLE = r"""
import errno
import logging
import os
import random
import sys
import threading
import time
from io import BytesIO
from pathlib import Path

import pdf_reme.shared.paths.app_paths as app_paths

data = Path(os.environ["PDFREME_TEST_DATA"])
app_paths.get_app_data_dir = lambda: data

from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)

# Ayarlar gerçek kayıt defterine değil geçici klasöre gider.
QCoreApplication.setOrganizationName("pdfreme_test")
QCoreApplication.setApplicationName("pdfreme_test")
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(
    QSettings.Format.IniFormat,
    QSettings.Scope.UserScope,
    str(data / "settings"),
)
assert Path(QSettings().fileName()).is_relative_to(data / "settings")

import pikepdf
from PIL import Image

from pdf_reme.infrastructure.database.base import Base
from pdf_reme.infrastructure.database.connection import engine
from pdf_reme.infrastructure.database.models.document import Document

assert "pdfreme_test" in str(engine.url)
Base.metadata.create_all(bind=engine)

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason as Reason,
    SourceRejectedError,
)
from pdf_reme.application.compression.options import CompressionProfile
from pdf_reme.application.compression.presets import get_preset_options
from pdf_reme.presentation import app_settings
from pdf_reme.presentation import backend_gateway as gw
from pdf_reme.presentation.i18n import get_language_manager

BALANCED = get_preset_options(CompressionProfile.BALANCED)
language = get_language_manager()
files = data / "files"
files.mkdir(parents=True)


def translation(key, code="tr"):
    previous = language.current_language
    language.set_language(code)
    text = language.tr(key)
    language.set_language(previous)
    assert text != key, (code, key)
    return text


def image_pdf(name):
    path = files / name
    buffer = BytesIO()
    pixels = random.Random(21).randbytes(600 * 400 * 3)
    Image.frombytes("RGB", (600, 400), pixels).save(
        buffer, format="JPEG", quality=95
    )
    with pikepdf.new() as pdf:
        image = pikepdf.Stream(pdf, buffer.getvalue())
        image.Type = pikepdf.Name.XObject
        image.Subtype = pikepdf.Name.Image
        image.Width = 600
        image.Height = 400
        image.ColorSpace = pikepdf.Name.DeviceRGB
        image.BitsPerComponent = 8
        image.Filter = pikepdf.Name.DCTDecode
        page = pdf.add_blank_page()
        page.obj.Resources = pikepdf.Dictionary(
            XObject=pikepdf.Dictionary(Im1=pdf.make_indirect(image))
        )
        page.obj.Contents = pdf.make_stream(b"q 150 0 0 100 20 400 cm /Im1 Do Q")
        pdf.save(path)
    return str(path)


def signed_pdf(name):
    path = files / name
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        signature = pikepdf.Dictionary(
            Type=pikepdf.Name.Sig,
            ByteRange=[0, 10, 20, 10],
            Contents=pikepdf.String(bytes(16)),
        )
        field = pikepdf.Dictionary(
            FT=pikepdf.Name.Sig, T=pikepdf.String("imza"), V=signature
        )
        pdf.Root.AcroForm = pikepdf.Dictionary(
            SigFlags=3, Fields=pikepdf.Array([field])
        )
        pdf.save(path)
    return str(path)


def encrypted_pdf(name):
    path = files / name
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.save(path, encryption=pikepdf.Encryption(owner="p", user="p"))
    return str(path)


def corrupt_pdf(name):
    path = files / name
    path.write_bytes(b"%PDF-1.7\nbozuk")
    return str(path)


def reason_of(action):
    try:
        action()
    except gw.OperationError as error:
        return error.reason
    raise AssertionError("OperationError bekleniyordu")


def outputs():
    directory = app_paths.AppPaths().generated_dir
    return sorted(directory.iterdir()) if directory.exists() else []


def assert_nothing_created():
    assert outputs() == [], outputs()
    assert gw.fetch_library_documents() == []
"""

ERROR_MAPPING = r"""
EXPECTED = {
    Reason.OUTPUT_INVALID: "compression_failed",
    Reason.RASTER_UNAVAILABLE: "raster_unavailable",
    Reason.OUTPUT_LOCKED: "output_locked",
    Reason.DISK_FULL: "disk_full",
    Reason.PERMISSION_DENIED: "permission_denied",
    Reason.HARD_LINK_UNSUPPORTED: "hard_link_unsupported",
    Reason.OUTPUT_WRITE_FAILED: "write_failed",
    Reason.SOURCE_CORRUPT: "corrupt_pdf",
    Reason.SOURCE_ENCRYPTED: "encrypted",
    Reason.SOURCE_SIGNED: "signed",
    Reason.SOURCE_CHANGED: "source_changed",
    Reason.SOURCE_TOO_LARGE: "source_too_large",
}
# Yeni bir neden eklenip eşlenmezse burada yakalanır.
assert set(EXPECTED) == set(Reason), set(Reason) ^ set(EXPECTED)

# Mesaj metni sonucu etkilemez; SourceRejectedError ValueError olsa da
# nedeniyle eşlenir.
for reason, code in EXPECTED.items():
    for kind in (CompressionError, SourceRejectedError):
        error = kind(reason, "şifreli sayfa geçersiz dosya adı")
        assert gw._operation_error_from(error).reason == code, (reason, code)


def disk_error(**attributes):
    error = OSError(attributes.pop("number", errno.EINVAL), "x")
    for name, value in attributes.items():
        setattr(error, name, value)
    return error


others = [
    (CompressionCancelled(), "cancelled"),
    (pikepdf.PdfError("x"), "corrupt_pdf"),
    (PermissionError("x"), "permission_denied"),
    (FileExistsError("x"), "output_exists"),
    (disk_error(number=errno.ENOSPC), "disk_full"),
    (disk_error(winerror=112), "disk_full"),
    (disk_error(winerror=39), "disk_full"),
    (disk_error(), "unknown"),
]
for error, code in others:
    assert gw._operation_error_from(error).reason == code, (error, code)

# Her kodun iki dilde metni var.
codes = set(EXPECTED.values()) | {code for _, code in others}
for code in codes:
    for name in ("tr", "en"):
        translation(f"op.error.{code}", name)

assert set(language._translations["tr"]) == set(language._translations["en"])
assert "bozuk" in translation("op.error.corrupt_pdf").lower()
assert "imza" in translation("op.error.signed").lower()
assert "şifre" in translation("op.error.encrypted").lower()
assert "disk" in translation("op.error.disk_full").lower()
"""

GATEWAY = r"""
messages = []


class Collect(logging.Handler):
    def emit(self, record):
        messages.append(record.getMessage())


logging.getLogger(gw.__name__).addHandler(Collect())

# --- gerçek kaynaklardan hata kodları, iz bırakmadan ---
for path, code in [
    (corrupt_pdf("gizli-belge-bozuk.pdf"), "corrupt_pdf"),
    (encrypted_pdf("gizli-belge-sifreli.pdf"), "encrypted"),
    (signed_pdf("gizli-belge-imzali.pdf"), "signed"),
    (str(files / "gizli-belge-yok.pdf"), "not_found"),
]:
    assert reason_of(lambda: gw.compress_pdf(path, "x", BALANCED)) == code, path
    assert reason_of(lambda: gw.analyze_for_compression(path, BALANCED)) == code
assert_nothing_created()
assert messages and not any("gizli-belge" in text for text in messages)

# --- disk ve kilit hataları ---
source = image_pdf("kaynak.pdf")
original = Path(source).read_bytes()
pipeline_class = gw.PdfCompressionPipeline
engine_class = type(pipeline_class()._engine)
publisher_class = type(pipeline_class()._publisher)


def failing(owner, name, error):
    real = getattr(owner, name)

    def raise_error(*args, **kwargs):
        raise error

    setattr(owner, name, raise_error)
    try:
        return reason_of(lambda: gw.compress_pdf(source, "x", BALANCED))
    finally:
        setattr(owner, name, real)


assert failing(engine_class, "apply", OSError(errno.ENOSPC, "x")) == "disk_full"
for reason, code in [
    (Reason.OUTPUT_LOCKED, "output_locked"),
    (Reason.DISK_FULL, "disk_full"),
]:
    error = CompressionError(reason, "x")
    assert failing(publisher_class, "publish", error) == code
assert failing(publisher_class, "publish", FileExistsError("x")) == "output_exists"
assert_nothing_created()

# Kayıt commit edilemezse yayınlanan dosya da geri alınır.
from sqlalchemy.orm import Session

assert failing(Session, "commit", RuntimeError("x")) == "conversion_failed"
assert_nothing_created()

# --- tahmin: PDF bir kez taranır ---
from dataclasses import replace

analysis_calls = []
real_analyze = pipeline_class._analyze


def counting(self, *args, **kwargs):
    analysis_calls.append(1)
    return real_analyze(self, *args, **kwargs)


pipeline_class._analyze = counting
forecast = gw.analyze_for_compression(source, BALANCED)
size = len(original)
assert forecast.analysis.file_size_bytes == size
assert forecast.analysis.page_count == 1
assert forecast.reachability is None
estimate = forecast.estimate
assert 0 < estimate.estimated_min_size_bytes <= estimate.estimated_max_size_bytes <= size

for target, expected in [
    (size * 2, "already_met"),
    (size - 1, "likely"),
    (1, "unlikely"),
]:
    again = gw.forecast_compression(
        forecast.analysis, replace(BALANCED, target_size_bytes=target)
    )
    assert again.reachability.value == expected, again.reachability
gw.forecast_compression(
    forecast.analysis, get_preset_options(CompressionProfile.STRONG)
)
assert len(analysis_calls) == 1
pipeline_class._analyze = real_analyze
assert_nothing_created()

token = CancellationToken()
token.cancel()
assert reason_of(
    lambda: gw.analyze_for_compression(source, BALANCED, token)
) == "cancelled"

# --- ilerleme metni ve yüzdesi ---
reports = []
gw.compress_pdf(
    source,
    "ilerleme",
    replace(BALANCED, target_size_bytes=size // 3),
    lambda percent, text: reports.append((percent, text)),
)
percents = [percent for percent, _ in reports]
texts = [text for _, text in reports]
assert percents == sorted(percents) and percents[-1] == 100, percents
for stage in ("analyzing", "compressing", "validating", "publishing"):
    assert any(translation(f"compress.stage.{stage}") in text for text in texts), stage
assert gw._stage_text(gw.CompressionStage.COMPRESSING, 2) == translation(
    "compress.stage.attempt"
).format(stage=translation("compress.stage.compressing"), attempt=2)
for stage in gw.CompressionStage:
    translation(f"compress.stage.{stage.value}", "en")

# --- eski kütüphane kayıtları listelenmeye devam eder ---
from pdf_reme.infrastructure.database.session import session_scope

legacy = [f"pdf_compress_{level}" for level in ("light", "balanced", "strong")]
with session_scope() as session:
    for generation_type in legacy:
        session.add(
            Document(
                display_name=f"eski_{generation_type}.pdf",
                stored_path=image_pdf(f"eski_{generation_type}.pdf"),
                document_type="pdf",
                library_section="generated",
                generation_type=generation_type,
                sha256="0" * 64,
                file_size=1,
                page_count=1,
                is_favorite=False,
                status="active",
            )
        )
listed = {
    item.generation_type
    for item in gw.fetch_library_documents()
    if item.display_name.startswith("eski_")
}
assert listed == set(legacy), listed
"""

PAGE = r"""
from pdf_reme.presentation.pages.compress_page import CompressPage
from pdf_reme.presentation.widgets.app_dialog import AppDialog
from pdf_reme.presentation.widgets.task_runner import TaskRunner

dialogs = []
AppDialog.inform = staticmethod(lambda *a, **k: dialogs.append(k))
AppDialog.choose = staticmethod(lambda *a, **k: dialogs.append(k))


def wait_idle(runner, timeout=60):
    end = time.time() + timeout
    while runner.is_running and time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    QCoreApplication.processEvents()
    assert not runner.is_running, "islem zaman asimina ugradi"


# Eski kullanıcı ayarı aynen okunur ve değiştirilmez.
app_settings._settings().setValue("defaults/compress_level", "strong")
page = CompressPage()
page.show()
assert page._level() == "strong"

source = image_pdf("kaynak.pdf")
pipeline_class = gw.PdfCompressionPipeline
real_compress = pipeline_class.compress
started = []
release = threading.Event()


def held(self, source_path, output, options, cancellation=None, progress=None):
    started.append(options)
    while not (release.is_set() or cancellation.is_cancelled):
        time.sleep(0.01)
    return real_compress(
        self, source_path, output, options, cancellation, progress
    )


pipeline_class.compress = held


def start():
    started.clear()
    release.clear()
    dialogs.clear()
    page._add_paths([source])
    page._on_compress()
    assert page._runner.is_running
    while not started:
        time.sleep(0.01)


# --- çift başlatma engellenir ---
start()
page._on_compress()
assert page._runner.run(lambda: None) is False
assert not page._compress_button.isEnabled()
release.set()
wait_idle(page._runner)
assert len(started) == 1 and len(dialogs) == 1, (started, dialogs)
documents = gw.fetch_library_documents()
assert [item.generation_type for item in documents] == ["pdf_compress_strong"]
assert app_settings._settings().value("defaults/compress_level") == "strong"

# --- iptal: dosya, kayıt ve diyalog yok ---
before = outputs()
start()
page._runner.cancel()
wait_idle(page._runner)
assert dialogs == [], dialogs
assert outputs() == before
assert len(gw.fetch_library_documents()) == 1
assert not page._busy_overlay.isVisible()
assert page._paths and page._compress_button.isEnabled()

# --- kapanış çalışan işi iptal edip bekler ---
start()
began = time.time()
page.shutdown()
assert time.time() - began < 10
QCoreApplication.processEvents()
wait_idle(page._runner)
assert outputs() == before
assert len(gw.fetch_library_documents()) == 1

pipeline_class.compress = real_compress

# --- seçildikten sonra bozulan dosya Türkçe hata penceresi açar ---
dialogs.clear()
broken = image_pdf("sonradan-bozulan.pdf")
page._add_paths([broken])
Path(broken).write_bytes(b"%PDF-1.7\nbozuk")
page._on_compress()
wait_idle(page._runner)
assert [item["body"] for item in dialogs] == [translation("op.error.corrupt_pdf")]

# --- TaskRunner: iptal ve geç iptal ---
runner = TaskRunner()
events = []
runner.succeeded.connect(lambda value: events.append(("ok", value)))
runner.errored.connect(lambda error: events.append(("error", type(error).__name__)))
runner.cancelled.connect(lambda: events.append(("cancelled", None)))


def finish(task, **options):
    events.clear()
    assert runner.run(task, **options)
    wait_idle(runner)
    return list(events)


def cancel_then_raise(token):
    token.cancel()
    token.raise_if_cancelled()


def cancel_then_return(token):
    token.cancel()
    return "bitti"


def fail():
    runner.cancel()
    raise ValueError("x")


assert finish(cancel_then_raise, cancellable=True) == [("cancelled", None)]
# Yayınlanmış sonuç geç gelen iptalle kaybolmaz.
assert finish(cancel_then_return, cancellable=True) == [("ok", "bitti")]
# İptal edilemeyen işler eskisi gibi davranır.
assert finish(fail) == [("error", "ValueError")]
assert finish(lambda: 5) == [("ok", 5)]
"""


@pytest.mark.parametrize(
    "scenario",
    [ERROR_MAPPING, GATEWAY, PAGE],
    ids=["error_mapping", "gateway", "page"],
)
def test_compression_gateway(tmp_path, scenario):
    src_dir = Path(__file__).resolve().parents[2] / "src"

    env = os.environ.copy()
    env["PYTHONPATH"] = str(src_dir)
    env["PDFREME_TEST_DATA"] = str(tmp_path / "pdfreme_test_data")
    env["PDF_REME_DATABASE_URL"] = (
        f"sqlite:///{(tmp_path / 'pdfreme_test.db').as_posix()}"
    )
    env["PYTHONIOENCODING"] = "utf-8"
    env["QT_QPA_PLATFORM"] = "offscreen"

    result = subprocess.run(
        [sys.executable, "-c", PREAMBLE + scenario + "\nprint('SCENARIO OK')"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SCENARIO OK" in result.stdout
