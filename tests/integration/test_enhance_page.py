"""Tarama iyileştirme ekranı. Gateway sahtedir; senaryo, gerçek ayarlara ve
kütüphaneye dokunmayan ayrı bir süreçte çalışır."""

import os
import subprocess
import sys
from pathlib import Path

from test_compression_gateway import PREAMBLE

SCENARIO = r"""
from datetime import datetime
from types import SimpleNamespace

from pdf_reme.application.enhancement.options import (
    ColorMode,
    DeskewMode,
    EdgeMode,
    EnhancementProfile,
    ImageAdjustments,
    ScanEnhancementOptions,
)
from pdf_reme.application.enhancement.presets import PROFILE_ADJUSTMENTS
from pdf_reme.application.enhancement.result import (
    EnhancementOutcome,
    PagePreview,
    PageResult,
    PageTreatment,
    PreviewImage,
    SkipReason,
)
from pdf_reme.presentation.pages.enhance_page import EnhancePage
from pdf_reme.presentation.widgets.app_dialog import AppDialog

AUTO_VALUES = ImageAdjustments(ColorMode.GRAYSCALE, 80, 20, 40, 0, 30)
PAGES = 6

gate = threading.Event()
gate.set()
sessions = []
calls = []
rendering = []
overlaps = []
open_errors = []


class FakePreview:
    def __init__(self, path):
        if open_errors:
            raise gw.OperationError(open_errors.pop())
        self.page_count = PAGES
        self.closed = False
        sessions.append(self)

    def render(self, page, options, cancellation):
        call = SimpleNamespace(page=page, options=options, cancelled=False)
        calls.append(call)
        overlaps.extend(rendering)
        rendering.append(call)
        try:
            while not gate.is_set():
                if cancellation.is_cancelled:
                    call.cancelled = True
                    cancellation.raise_if_cancelled()
                time.sleep(0.005)
        finally:
            rendering.remove(call)
        image = PreviewImage(40, 60, bytes(40 * 60 * 3))
        result = PageResult(
            page,
            PageTreatment.IMAGE,
            adjustments=options.adjustments or AUTO_VALUES,
        )
        return PagePreview(image, image, result)

    def close(self):
        overlaps.extend(rendering)
        self.closed = True


gw.EnhancementPreview = FakePreview

informed = []
chosen = []
AppDialog.inform = staticmethod(lambda *a, **k: informed.append(k))
AppDialog.choose = staticmethod(lambda *a, **k: chosen.append(k))


def wait_for(condition, timeout=30):
    end = time.time() + timeout
    while not condition() and time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    QCoreApplication.processEvents()
    assert condition(), "zaman asimi"


def pdf(name):
    path = files / name
    with pikepdf.new() as document:
        for _ in range(PAGES):
            document.add_blank_page()
        document.save(path)
    return str(path)


language.set_language("tr")
page = EnhancePage()
page.resize(900, 700)
page.show()
settings = page._settings
session = page._session
shown = []
session.rendered.connect(
    lambda number, preview, *_: shown.append(preview.result)
)


def settle():
    wait_for(lambda: session.is_idle)


def run_enabled():
    return page._run_button.isEnabled()


# --- dosya seçilir seçilmez Otomatik profille çalıştırılabilir ---
first = pdf("ilk.pdf")
page._add_paths([first])
assert run_enabled()
assert settings.name_input.text() == "ilk_iyilestirilmis"
assert settings.options() == ScanEnhancementOptions()
settle()
assert calls[-1].options == ScanEnhancementOptions()
# Otomatik'te alanlar önizlemenin döndürdüğü değerlerle dolar.
assert settings.sliders["background"].value() == AUTO_VALUES.background

# --- sayfa, eğiklik, kenar ve raster profili değiştirmez ---
settings.deskew_buttons["manual"].click()
settings.angle_input.setValue(-2.5)
settings.edges_grid.buttons["crop"].click()
settings.raster_check.setChecked(True)
options = settings.options()
assert options.profile is EnhancementProfile.AUTO
assert options.adjustments is None
assert (options.deskew, options.angle) == (DeskewMode.MANUAL, -2.5)
assert options.edges is EdgeMode.CROP and options.allow_page_raster

# --- hazır profil değerleri; elle değişiklik Özel'e geçirir ---
settings.profile_grid.buttons["text"].click()
text_values = PROFILE_ADJUSTMENTS[EnhancementProfile.TEXT]
assert settings.options().adjustments == text_values
settings.sliders["contrast"].slider.setValue(12)
options = settings.options()
assert options.profile is EnhancementProfile.CUSTOM
assert options.adjustments.contrast == 12
assert options.adjustments.background == text_values.background

# --- sıfırlama ---
page._reset_button.click()
assert settings.options() == ScanEnhancementOptions()
assert settings.selected_pages() == (True, None)

# --- sayfa seçimi ---
settings.page_buttons["selected"].click()
settings.pages_input.setText("1-3, 9")
assert settings.selected_pages()[0] is False and not run_enabled()
assert settings.pages_error.isVisibleTo(settings)
settings.pages_input.setText("2-3, 5")
assert settings.selected_pages() == (True, (2, 3, 5)) and run_enabled()
assert page._preview.badge.isVisibleTo(page)
settings.page_toggle_button.click()
assert settings.selected_pages() == (True, (1, 2, 3, 5))
assert not page._preview.badge.isVisibleTo(page)
assert settings.options().profile is EnhancementProfile.AUTO
settle()

# --- hızlı değişiklikte eski çizim iptal edilir, yalnız sonuncu gösterilir ---
gate.clear()
start = len(calls)
shown.clear()
contrast = settings.sliders["contrast"].slider
contrast.setValue(10)
wait_for(lambda: len(calls) == start + 1)
for value in (20, 30, 40):
    contrast.setValue(value)
wait_for(lambda: len(calls) == start + 2)
assert calls[start].cancelled and not calls[start + 1].cancelled
gate.set()
settle()
assert len(calls) == start + 2 and not overlaps
assert [result.adjustments.contrast for result in shown] == [40]

# --- dil değişince metinler ve varsayılan ad güncellenir ---
language.set_language("en")
# Ana pencere dil değişince sayfaları böyle yeniler.
page.retranslate_ui()
assert page._run_button.text() == translation("enhance.action", "en")
assert settings.name_input.text() == "ilk_enhanced"
language.set_language("tr")
page.retranslate_ui()

# --- dosya değişince önceki oturum kapanır, ayarlar sıfırlanır ---
previous = sessions[-1]
page._add_paths([pdf("ikinci.pdf")])
settle()
assert previous.closed and sessions[-1] is not previous
assert not sessions[-1].closed
assert settings.options() == ScanEnhancementOptions()

# --- gizlenen ekran dosyayı bırakır; dönünce önizleme sürer ---
settings.profile_grid.buttons["text"].click()
settle()
previous = sessions[-1]
start = len(calls)
page.hide()
wait_for(lambda: previous.closed)
settle()
assert len(calls) == start and run_enabled()
page.show()
settle()
assert sessions[-1] is not previous and not sessions[-1].closed
assert len(calls) == start + 1
assert calls[-1].options.profile is EnhancementProfile.TEXT
page._reset_button.click()
settle()

# --- hata kodları ---
for reason in ("nothing_to_enhance", "enhancement_failed"):

    def failing(*args, reason=reason):
        raise gw.OperationError(reason)

    gw.enhance_pdf = failing
    page._run_button.click()
    wait_for(lambda: not page._runner.is_running)
    assert informed[-1]["body"] == translation(f"op.error.{reason}")
    assert run_enabled()

# --- iptal: ileti yok, önizleme sürer ---
started = threading.Event()


def cancelled_run(path, name, options, report, cancellation):
    started.set()
    while not cancellation.is_cancelled:
        time.sleep(0.005)
    cancellation.raise_if_cancelled()


gw.enhance_pdf = cancelled_run
reported = len(informed)
page._run_button.click()
wait_for(started.is_set)
page._runner.cancel()
wait_for(lambda: not page._runner.is_running)
assert len(informed) == reported and not chosen and run_enabled()
start = len(calls)
settings.profile_grid.buttons["faded"].click()
settle()
assert len(calls) == start + 1

# --- sonuç penceresi ---
outcome = EnhancementOutcome(
    source_path=files / "ikinci.pdf",
    output_path=files / "cikti.pdf",
    profile=EnhancementProfile.FADED,
    page_count=PAGES,
    pages=(
        PageResult(1, PageTreatment.IMAGE, angle=1.2),
        PageResult(2, PageTreatment.RASTER),
        PageResult(3, PageTreatment.SKIPPED, skip_reason=SkipReason.NO_SCAN),
        PageResult(4, PageTreatment.SKIPPED, skip_reason=SkipReason.NO_SCAN),
        PageResult(5, PageTreatment.SKIPPED, skip_reason=SkipReason.TOO_LARGE),
    ),
    original_size_bytes=1024 * 1024,
    output_size_bytes=2 * 1024 * 1024,
    elapsed_seconds=1.5,
)
document = SimpleNamespace(
    id="1",
    display_name="Cikti.pdf",
    document_type="pdf",
    page_count=PAGES,
    file_size=2 * 1024 * 1024,
    created_at=datetime(2026, 1, 2),
    stored_path=str(files / "cikti.pdf"),
)
requested = []


def succeeding(path, name, options, report, cancellation):
    requested.append((name, options))
    return SimpleNamespace(document=document, outcome=outcome)


gw.enhance_pdf = succeeding
settings.page_buttons["selected"].click()
settings.pages_input.setText("1-5")
page._run_button.click()
wait_for(lambda: chosen and not page._runner.is_running)

name, options = requested[0]
assert name == "ikinci_iyilestirilmis"
assert options.profile is EnhancementProfile.FADED
assert options.pages == (1, 2, 3, 4, 5)
details = dict(chosen[0]["details"])
row = lambda key: details[translation(f"enhance.result.{key}")]
assert row("processed") == "2 / 5"
assert row("deskewed") == "1" and row("rasterized") == "1"
assert row("skipped").splitlines() == [
    f"{translation('enhance.skip.no_scan')}: 3-4",
    f"{translation('enhance.skip.too_large')}: 5",
]
assert row("duration") == translation("enhance.result.seconds").format(
    value="1,5"
)
assert row("before").startswith("1") and row("after").startswith("2")
assert translation("enhance.success_larger") in chosen[0]["body"]
assert not page._paths and all(item.closed for item in sessions)

# --- önizlemesi açılamayan imzalı dosya iyileştirilemez ---
open_errors.append("signed")
page._add_paths([pdf("imzali.pdf")])
settle()
assert not run_enabled()
assert page._preview.view._message == translation("enhance.error.signed")

# --- kapanış, süren çizimi iptal eder ve oturumu kapatır ---
gate.clear()
start = len(calls)
page._add_paths([pdf("son.pdf")])
wait_for(lambda: len(calls) == start + 1)
page.shutdown()
assert calls[-1].cancelled and sessions[-1].closed and not overlaps
"""


def test_enhance_page(tmp_path):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    env["PDFREME_TEST_DATA"] = str(tmp_path / "pdfreme_test_data")
    env["PDF_REME_DATABASE_URL"] = (
        f"sqlite:///{(tmp_path / 'pdfreme_test.db').as_posix()}"
    )
    env["PYTHONIOENCODING"] = "utf-8"
    env["QT_QPA_PLATFORM"] = "offscreen"

    result = subprocess.run(
        [sys.executable, "-c", PREAMBLE + SCENARIO + "\nprint('SCENARIO OK')"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SCENARIO OK" in result.stdout
    # Qt yuvalarında yükselen hatalar süreci düşürmez; burada yakalanır.
    assert "Traceback" not in result.stderr, result.stderr
