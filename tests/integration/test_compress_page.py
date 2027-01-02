"""Sıkıştırma ekranı. Her senaryo, gerçek ayarlara ve kütüphaneye
dokunmayan ayrı bir süreçte çalışır."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_compression_gateway import PREAMBLE

COMMON = r"""
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

from pdf_reme.application.color_mode import ColorConversionSummary, ColorMode
from pdf_reme.application.compression.options import PdfCompressionOptions
from pdf_reme.application.compression.result import CompressionOutcome
from pdf_reme.application.compression.selection import (
    OriginalPreservedReason as Kept,
)
from pdf_reme.application.compression.target_optimizer import (
    TargetReachability,
)
from pdf_reme.presentation import app_settings
from pdf_reme.presentation.pages.compress_page import CompressPage
from pdf_reme.presentation.widgets.app_dialog import AppDialog, DialogItem
from pdf_reme.presentation.widgets import task_runner

MB = 1024 * 1024
Pipeline = gw.PdfCompressionPipeline
real_analyze = Pipeline.analyze
real_compress = gw.compress_pdf

dialogs = []


def capture_dialogs():
    AppDialog.inform = staticmethod(lambda *a, **k: dialogs.append(k))
    AppDialog.choose = staticmethod(lambda *a, **k: dialogs.append(k))


def wait_for(condition, timeout=60):
    end = time.time() + timeout
    while not condition() and time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    QCoreApplication.processEvents()
    assert condition(), "zaman asimi"


def wait_analysis(page):
    wait_for(lambda: not page._analysis_runner.is_running)


def wait_run(page):
    wait_for(lambda: not page._runner.is_running)


def new_page():
    page = CompressPage()
    page.resize(900, 700)
    page.show()
    return page


def shown(page, label):
    return label.text() if label.isVisibleTo(page) else ""


def values(page):
    return tuple(edit.text() for edit in page._number_inputs())


def editable(page):
    return {edit.isEnabled() for edit in page._number_inputs()}


def type_into(edit, text):
    edit.selectAll()
    QTest.keyClick(edit, Qt.Key.Key_Delete)
    QTest.keyClicks(edit, text)


def pick(page, level):
    page._level_buttons[level].click()


def two_page_pdf(name):
    path = files / name
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.add_blank_page()
        pdf.save(path)
    return str(path)


gate = threading.Event()
analyzed = []
analysis_ignores_cancel = []


def held_analyze(
    self, path, cancellation=None, color_mode=ColorMode.ORIGINAL
):
    analyzed.append(Path(path).name)
    while not gate.is_set():
        if cancellation.is_cancelled and not analysis_ignores_cancel:
            cancellation.raise_if_cancelled()
        time.sleep(0.01)
    return real_analyze(self, path, None, color_mode)


Pipeline.analyze = held_analyze
gate.set()


def document():
    return SimpleNamespace(
        id="1",
        display_name="Çıktı.pdf",
        document_type="pdf",
        page_count=3,
        file_size=MB,
        created_at=datetime(2026, 1, 2),
        stored_path=str(files / "cikti.pdf"),
    )


def outcome(**changes):
    fields = dict(
        source_path=files / "kaynak.pdf",
        output_path=files / "cikti.pdf",
        original_size_bytes=2 * MB,
        output_size_bytes=MB,
        page_count=3,
        profile=CompressionProfile.BALANCED,
        target_size_bytes=None,
        attempt_count=1,
        floor_reached=False,
        original_preserved_reason=None,
        rasterized=False,
        changed_image_count=1,
        skipped_image_count=0,
        unsupported_image_count=0,
        elapsed_seconds=1.25,
    )
    fields.update(changes)
    return CompressionOutcome(**fields)
"""

FORM = r"""
app_settings._settings().setValue("defaults/compress_level", "light")
capture_dialogs()
page = new_page()

# --- ayarlardaki varsayılan profil; hazır değerler dolu ama kilitli ---
assert page._level() == "light"
assert values(page) == ("150", "220", "85") and editable(page) == {False}
source = image_pdf("kaynak.pdf")
page._add_paths([source])
wait_analysis(page)
assert page._compress_button.isEnabled()
assert shown(page, page._level_warning) == ""

pick(page, "strong")
assert values(page) == ("72", "100", "52")
assert shown(page, page._level_warning) == translation("compress.strong_warning")

# --- Özel son profilin değerleriyle başlar ve sonradan korunur ---
pick(page, "custom")
assert values(page) == ("72", "100", "52") and editable(page) == {True}
type_into(page._min_dpi_input, "90")
type_into(page._max_dpi_input, "180")
type_into(page._quality_input, "55")
pick(page, "balanced")
assert values(page) == ("96", "144", "72") and editable(page) == {False}
pick(page, "custom")
assert values(page) == ("90", "180", "55")
assert page._compress_options() == PdfCompressionOptions(
    CompressionProfile.CUSTOM, 90, 180, 55
)

# --- doğrulama mesajları ---
dpi_range = translation("compress.invalid_range").format(min=36, max=600)
quality_range = translation("compress.invalid_range").format(min=10, max=100)
order = translation("compress.invalid_dpi_order")
errors = (page._min_dpi_error, page._max_dpi_error, page._quality_error)
valid = ("90", "180", "55")

for index, text, expected in (
    (0, "", ("", "", "")),
    (0, "20", (dpi_range, "", "")),
    (0, "700", (dpi_range, "", "")),
    (0, "200", (order, "", "")),
    (1, "", ("", "", "")),
    (1, "601", ("", dpi_range, "")),
    (2, "", ("", "", "")),
    (2, "5", ("", "", quality_range)),
    (2, "101", ("", "", quality_range)),
):
    type_into(page._number_inputs()[index], text)
    assert tuple(shown(page, label) for label in errors) == expected, (
        index, text,
    )
    assert not page._compress_button.isEnabled(), (index, text)
    assert page._estimate_headline.text() == translation(
        "compress.estimate.invalid"
    )
    type_into(page._number_inputs()[index], valid[index])
    assert page._compress_button.isEnabled()

page._name_input.setText("  ")
assert not page._compress_button.isEnabled()
page._name_input.setText("cikti")

# --- hedef boyut: virgül, nokta, birim dönüşümü ---
assert not page._target_box.isVisible()
page._target_check.setChecked(True)
assert page._target_box.isVisible()
assert not page._compress_button.isEnabled()
assert shown(page, page._target_error) == ""

for text in ("1,5", "1.5"):
    type_into(page._target_input, text)
    assert page._compress_options().target_size_bytes == int(1.5 * MB)
    assert page._compress_button.isEnabled()

for text in ("0", ",", "0,0000"):
    type_into(page._target_input, text)
    assert shown(page, page._target_error) == translation(
        "compress.invalid_target"
    ), text
    assert not page._compress_button.isEnabled()

type_into(page._target_input, "abc-1")
assert page._target_input.text() == "1"

type_into(page._target_input, "1,5")
page._unit_buttons["KB"].click()
assert page._target_input.text() == "1536"
assert page._target_bytes() == int(1.5 * MB)
page._unit_buttons["MB"].click()
assert page._target_input.text() == "1,5"
type_into(page._target_input, "")
page._unit_buttons["KB"].click()
type_into(page._target_input, "500")
assert page._target_bytes() == 500 * 1024
page._unit_buttons["MB"].click()
assert page._target_input.text() == "0,4883"
assert abs(page._target_bytes() - 500 * 1024) < 100

# --- kalite tabanı ipucu ---
floor = translation("compress.quality_floor")
assert shown(page, page._floor_hint) == floor.format(floor=55)
pick(page, "balanced")
assert shown(page, page._floor_hint) == floor.format(floor=60)
assert page._compress_options().target_size_bytes is not None

# --- hedef için kaliteyi düşürme: yalnızca etkisi varken ve izinle ---
assert not page._quality_check.isVisibleTo(page)
pick(page, "custom")
assert page._quality_check.isVisibleTo(page)
assert not page._quality_check.isChecked()
assert page._compress_options().allow_quality_reduction is False
page._quality_check.setChecked(True)
assert page._compress_options().allow_quality_reduction is True
assert shown(page, page._floor_hint) == floor.format(floor=45)
type_into(page._quality_input, "45")
assert not page._quality_check.isVisibleTo(page)
assert page._compress_options().allow_quality_reduction is False
type_into(page._quality_input, "55")
page._target_check.setChecked(False)
assert page._compress_options().allow_quality_reduction is False
page._target_check.setChecked(True)
pick(page, "balanced")
assert page._compress_options().allow_quality_reduction is False

# --- görüntüye çevirme: kapalı başlar, dosya değişince kapanır ---
assert not page._raster_check.isChecked()
assert shown(page, page._raster_warning) == ""
assert page._compress_options().allow_raster_fallback is False
page._raster_check.setChecked(True)
assert shown(page, page._raster_warning) == translation(
    "compress.raster_warning"
)
assert page._compress_options().allow_raster_fallback is True

# --- sekme sırası görsel sıra ---
order = [
    *page._level_buttons.values(),
    *page._color_buttons.values(),
    page._target_check,
    page._target_input,
    *page._unit_buttons.values(),
    page._quality_check,
    page._raster_check,
    page._name_input,
    page._compress_button,
]
chain, widget = [], order[0]
for _ in range(400):
    if widget in order and widget not in chain:
        chain.append(widget)
    widget = widget.nextInFocusChain()
assert chain == order

page._add_paths([image_pdf("diger.pdf")])
assert not page._raster_check.isChecked()
assert not page._quality_check.isChecked()
assert page._name_input.text() == "diger_sikistirilmis"
assert not any("raster" in key for key in app_settings._settings().allKeys())
wait_analysis(page)

# --- dil ve tema çalışma anında değişir ---
assert page._format_size(3 * MB // 2) == "1,5 MB"
assert page._format_size_range(MB, 2 * MB) == "1,0–2,0 MB"
assert page._format_size_range(512 * 1024, 2 * MB) == "512 KB–2,0 MB"
assert page._format_size_range(MB, MB) == "1,0 MB"
language.set_language("en")
page.retranslate_ui()
assert page._format_size(3 * MB // 2) == "1.5 MB"
assert page._format_percent(30.2, 49.8) == "30–50%"
assert page._compress_button.text() == translation("compress.action", "en")
assert page._level_buttons["custom"].text() == "Custom"
assert page._target_check.text() == translation("compress.target_check", "en")
assert page._min_dpi_input.accessibleName() == "Minimum DPI"
language.set_language("tr")
page.retranslate_ui()
assert page._format_percent(30.2, 49.8) == "%30–50"

from pdf_reme.presentation.theme import get_theme_manager

for theme in ("dark", "light"):
    get_theme_manager().set_theme(theme)
    page.apply_theme()
    assert page._estimate_headline.text()

# --- uzun ad kısaltılır, sayfa yatayda taşmaz ---
long_name = "W" * 90 + ".pdf"
page._add_paths([image_pdf(long_name)])
wait_analysis(page)
label = page._file_row.findChild(QLabel, "opFileName")
assert label.text() == label.toolTip() == long_name
assert label.width() < label.fontMetrics().horizontalAdvance(long_name)
picture = label.grab().toImage()
label.setText("W" * 200 + ".pdf")
assert label.grab().toImage() == picture, "yalnızca sığan kısım çizilir"
assert page._scroll.horizontalScrollBar().maximum() == 0

# --- ayar değişikliği ve temizleme varsayılana döner ---
app_settings._settings().setValue("defaults/compress_level", "strong")
page.apply_defaults()
assert page._level() == "strong" and values(page) == ("72", "100", "52")
page.clear_files()
assert not page._target_check.isChecked() and page._target_input.text() == ""
assert page._name_input.text() == ""
assert not dialogs
"""

ANALYSIS = r"""
capture_dialogs()
page = new_page()
source = image_pdf("kaynak.pdf")
headline = page._estimate_headline.text
analyzing = translation("compress.estimate.analyzing")

# --- analiz arka planda; sıkıştırmayı engellemez ---
gate.clear()
page._add_paths([source])
assert page._analysis_runner.is_running and headline() == analyzing
assert page._compress_button.isEnabled()
gate.set()
wait_analysis(page)
assert headline().startswith("Tahmini ") and "küçülme" in headline()
assert page._estimate_info.text().endswith("1 sayfa  •  1 görsel")

# --- değiştirilmeyecek maskeler ayrıca sayılır ---
analysis = page._analysis
image = analysis.images[0]
mask = replace(image, is_image_mask=True, stream_size_bytes=2048)
page._analysis = replace(analysis, images=(image, mask, mask))
page._update_estimate()
assert page._estimate_info.text().endswith(
    "3 görsel (2 maske, 4 KB: değiştirilmez)"
)
page._analysis = analysis
page._update_estimate()
assert shown(page, page._estimate_note) == translation(
    "compress.estimate.disclaimer"
)
assert shown(page, page._reach_label) == ""

# --- seçenek değişince PDF yeniden taranmaz ---
for level in ("light", "strong", "custom", "balanced"):
    pick(page, level)
page._target_check.setChecked(True)
type_into(page._target_input, "0,01")
page._raster_check.setChecked(True)
assert analyzed == ["kaynak.pdf"], analyzed
assert shown(page, page._estimate_note) == translation(
    "compress.estimate.disclaimer_raster"
)

# --- ulaşılabilirlik metinleri ---
type_into(page._target_input, "100")
assert headline() == translation("compress.estimate.reach.already_met")
assert shown(page, page._estimate_note) == ""

real_forecast = gw.forecast_compression
forced = {}


def forecast(analysis, options):
    result = real_forecast(analysis, options)
    return replace(result, **forced)


gw.forecast_compression = forecast
type_into(page._target_input, "0,001")

for reachability, raster, key in (
    (TargetReachability.LIKELY, False, "likely"),
    (TargetReachability.UNCERTAIN, False, "uncertain"),
    (TargetReachability.UNLIKELY, False, "unlikely"),
    (TargetReachability.UNLIKELY, True, "unlikely_raster"),
):
    forced["reachability"] = reachability
    page._raster_check.setChecked(raster)
    page._update_view()
    assert shown(page, page._reach_label) == translation(
        f"compress.estimate.reach.{key}"
    ), key

forced["estimate"] = SimpleNamespace(best_case_savings_percent=0.4)
page._update_view()
assert headline() == translation("compress.estimate.no_gain")
gw.forecast_compression = real_forecast

# --- eski sonuç yok sayılır: iptali duymayan iş geç biter ---
page.clear_files()
analyzed.clear()
analysis_ignores_cancel.append(True)
gate.clear()
page._add_paths([source])
wait_for(lambda: analyzed)
page._add_paths([two_page_pdf("iki-sayfa.pdf")])
assert headline() == analyzing
gate.set()
wait_for(lambda: page._analysis is not None)
wait_analysis(page)
assert analyzed == ["kaynak.pdf", "iki-sayfa.pdf"]
assert page._analysis.page_count == 2
analysis_ignores_cancel.clear()

# --- dosya kaldırılınca süren analiz iptal edilir ---
page.clear_files()
gate.clear()
page._add_paths([source])
page._remove_file(0)
wait_analysis(page)
assert page._analysis is None and page._analysis_error is None
gate.set()

# --- imzalı belge: neden gösterilir, sıkıştırma kapalı ---
page._add_paths([signed_pdf("imzali.pdf")])
wait_analysis(page)
assert headline() == translation("compress.estimate.failed")
assert shown(page, page._estimate_warning) == translation("op.error.signed")
assert not page._compress_button.isEnabled()
page._on_compress()
assert not page._runner.is_running


# --- beklenmeyen analiz hatası sıkıştırmayı engellemez ---
def broken_analyze(self, path, cancellation, color_mode):
    raise RuntimeError("x")


Pipeline.analyze = broken_analyze
page._add_paths([source])
wait_analysis(page)
assert headline() == translation("compress.estimate.failed")
assert shown(page, page._estimate_warning) == ""
assert page._compress_button.isEnabled()
assert not dialogs, dialogs
"""

RESULTS = r"""
capture_dialogs()
page = new_page()
source = image_pdf("kaynak.pdf")
received = []


# --- seçenekler olduğu gibi arka uca gider ---
def spy(path, name, options, report, cancellation):
    received.append((name, options))
    return real_compress(path, name, options, report, cancellation)


gw.compress_pdf = spy
page._add_paths([source])
pick(page, "strong")
page._target_check.setChecked(True)
type_into(page._target_input, "0,1")
page._on_compress()
wait_run(page)
assert received == [
    (
        "kaynak_sikistirilmis",
        replace(
            get_preset_options(CompressionProfile.STRONG),
            target_size_bytes=round(0.1 * MB),
        ),
    )
]
assert len(dialogs) == 1 and dict(dialogs[0]["details"])["Hedef"]
assert page._paths == []


def result_dialog(result_outcome):
    gw.compress_pdf = lambda *arguments: SimpleNamespace(
        outcome=result_outcome, document=document()
    )
    dialogs.clear()
    page._add_paths([source])
    page._on_compress()
    wait_run(page)
    assert len(dialogs) == 1 and page._paths == []
    return dialogs[0]


dialog = result_dialog(outcome())
assert dialog["title"] == translation("compress.success_title")
assert dialog["body"] == translation("compress.success_body")
assert dialog["variant"] == "success" and dialog["confirm_action"] == "view"
assert dialog["details"] == [
    ("Önce", "2,0 MB"),
    ("Sonra", "1,0 MB"),
    ("Kazanç", "1,0 MB (%50)"),
    ("Profil", "Dengeli"),
    ("Süre", "1,2 sn"),
]
assert "1,0 MB" in dialog["items"][0].detail

dialog = result_dialog(outcome(target_size_bytes=3 * MB // 2))
assert dialog["title"] == translation("compress.success_title")
assert dict(dialog["details"])["Hedef"] == "1,5 MB · ulaşıldı"

dialog = result_dialog(outcome(target_size_bytes=MB // 2))
assert dialog["title"] == translation("compress.target_missed_title")
assert dialog["body"] == translation("compress.target_missed_body")
assert dialog["variant"] == "info"
assert dict(dialog["details"])["Hedef"] == "512 KB · 512 KB aşıldı"

dialog = result_dialog(outcome(target_size_bytes=MB - 1))
assert dict(dialog["details"])["Hedef"].endswith("1 KB aşıldı")

for reason in Kept:
    dialog = result_dialog(
        outcome(
            original_preserved_reason=reason,
            output_size_bytes=2 * MB,
            skipped_image_count=2,
            changed_image_count=0,
        )
    )
    rows = dict(dialog["details"])
    assert dialog["title"] == translation("compress.preserved_title")
    assert dialog["body"] == translation(f"compress.preserved.{reason.value}")
    assert dialog["variant"] == "info"
    assert rows["Kazanç"] == "Yok" and "Görseller" not in rows

dialog = result_dialog(outcome(rasterized=True, changed_image_count=0))
assert dict(dialog["details"])["Yöntem"] == translation(
    "compress.result.rasterized"
)

dialog = result_dialog(
    outcome(skipped_image_count=2, unsupported_image_count=1)
)
assert dict(dialog["details"])["Görseller"] == (
    "3 görsel değiştirilmeden korundu"
)

# --- korunan görsellerin nedeni bellidir ---
dialog = result_dialog(
    outcome(
        skipped_image_count=6,
        unsupported_image_count=1,
        within_limits_image_count=4,
        no_gain_image_count=1,
    )
)
assert dict(dialog["details"])["Görseller"].splitlines() == [
    translation("compress.result.images_kept").format(count=7),
    translation("compress.result.images_within_limits").format(count=4),
    translation("compress.result.images_no_gain").format(count=1),
    translation("compress.result.images_unsafe").format(count=2),
]

language.set_language("en")
page.retranslate_ui()
dialog = result_dialog(outcome(target_size_bytes=MB // 2))
assert dialog["title"] == "Target size not reached"
assert dict(dialog["details"]) == {
    "Before": "2.0 MB",
    "After": "1.0 MB",
    "Saved": "1.0 MB (50%)",
    "Profile": "Balanced",
    "Target": "512 KB · 512 KB over",
    "Time": "1.2 s",
}

# Süren inceleme, uygulamanın kapanışındaki gibi durdurulup beklenir.
page.shutdown()
task_runner.wait_for_abandoned_tasks()
"""

COLORS = r"""
capture_dialogs()
page = new_page()
source = image_pdf("kaynak.pdf")
headline = page._estimate_headline.text


def color(mode):
    page._color_buttons[mode].click()


def note(key, code="tr", **values):
    return translation(f"compress.color_note.{key}", code).format(**values)


# --- renkler, kullanıcı istemedikçe değişmez ---
assert page._color_mode() is ColorMode.ORIGINAL
page._add_paths([source])
wait_analysis(page)
assert page._compress_options().color_mode is ColorMode.ORIGINAL
assert page._analysis.conversion is None
assert shown(page, page._estimate_warning) == ""

# --- renk modu değişince tahmin çevrilmiş kopyadan yenilenir ---
gate.clear()
color("grayscale")
assert page._compress_options().color_mode is ColorMode.GRAYSCALE
assert page._color_hint.text() == translation("compress.color_hint.grayscale")
assert headline() == translation("compress.estimate.converting")
gate.set()
wait_analysis(page)
assert page._analysis.conversion.mode is ColorMode.GRAYSCALE
size = page._format_size(Path(source).stat().st_size)
assert page._estimate_info.text().startswith(size)

# --- aynı moda yeniden basmak veya diğer seçenekler yeniden taramaz ---
analyzed.clear()
color("grayscale")
pick(page, "strong")
assert not analyzed

# --- gerçek sıkıştırma: çıktı gri, sonuç penceresi modu yazar ---
page._on_compress()
wait_run(page)
assert dict(dialogs[0]["details"])["Renk"] == "Gri tonlama"
(output,) = (data / "library").rglob("*.pdf")
with pikepdf.open(output) as pdf:
    (image,) = pdf.pages[0].images.values()
    assert image.ColorSpace == "/DeviceGray"

# --- yeni dosyada seçim sıfırlanır; mod kalıcı ayara yazılmaz ---
assert page._color_mode() is ColorMode.ORIGINAL
page._add_paths([source])
color("black_white")
page._add_paths([two_page_pdf("iki-sayfa.pdf")])
assert page._color_mode() is ColorMode.ORIGINAL
assert not any("color" in key for key in app_settings._settings().allKeys())
wait_analysis(page)

# --- renksiz belge açıkça söylenir ---
color("grayscale")
wait_analysis(page)
assert shown(page, page._estimate_warning) == note("already")

# --- çevrilemeyen sayfalar tahminde ve sonuçta bildirilir ---
summary = ColorConversionSummary(
    ColorMode.BLACK_WHITE, 2 * MB, True, original_color_pages=2, gray_pages=3
)
page._analysis = replace(page._analysis, conversion=summary)
page._update_view()
notes = [note("original", count=2), note("gray", count=3)]
assert shown(page, page._estimate_warning) == " ".join(notes)

page._target_check.setChecked(True)
type_into(page._target_input, "100")
assert headline() == translation("compress.estimate.reach.met_by_conversion")


def result_dialog(**changes):
    result = outcome(conversion=summary, **changes)
    gw.compress_pdf = lambda *arguments: SimpleNamespace(
        outcome=result, document=document()
    )
    dialogs.clear()
    page._add_paths([source])
    page._on_compress()
    wait_run(page)
    return dialogs[0]


dialog = result_dialog()
assert dialog["body"] == translation("compress.success_body")
assert dict(dialog["details"])["Renk"] == " · ".join(["Siyah-beyaz", *notes])

# --- çevrildi ama küçülmedi: kazanç varmış gibi gösterilmez ---
for target, title in (
    (None, "compress.success_title"),
    (MB, "compress.target_missed_title"),
):
    dialog = result_dialog(
        output_size_bytes=3 * MB, target_size_bytes=target
    )
    assert dialog["title"] == translation(title)
    assert dialog["body"] == translation("compress.converted_body")
    assert dict(dialog["details"])["Kazanç"] == "Yok"

language.set_language("en")
page.retranslate_ui()
assert [button.text() for button in page._color_buttons.values()] == [
    "Keep original colors",
    "Grayscale",
    "Black and white",
]
assert dict(result_dialog()["details"])["Color"] == " · ".join(
    [
        "Black and white",
        note("original", "en", count=2),
        note("gray", "en", count=3),
    ]
)

# Süren inceleme, uygulamanın kapanışındaki gibi durdurulup beklenir.
page.shutdown()
task_runner.wait_for_abandoned_tasks()
"""

ESTIMATE = r"""
import random
from io import BytesIO

from pikepdf import Dictionary, Name
from PIL import Image

capture_dialogs()
page = new_page()
headline = page._estimate_headline.text
size = page._format_size


def photo_pdf(name, pages, quality=95):
    path = files / name
    rng = random.Random(3)
    with pikepdf.new() as pdf:
        for _ in range(pages):
            buffer = BytesIO()
            Image.frombytes("RGB", (30, 30), rng.randbytes(2700)).resize(
                (400, 400), Image.Resampling.BICUBIC
            ).save(buffer, format="JPEG", quality=quality)
            sheet = pdf.add_blank_page(page_size=(200, 200))
            image = pdf.make_stream(
                buffer.getvalue(),
                Type=Name.XObject,
                Subtype=Name.Image,
                Width=400,
                Height=400,
                ColorSpace=Name.DeviceRGB,
                BitsPerComponent=8,
                Filter=Name.DCTDecode,
            )
            sheet.obj.Resources = Dictionary(XObject=Dictionary(Im=image))
            sheet.obj.Contents = pdf.make_stream(
                b"q 200 0 0 200 0 0 cm /Im Do Q"
            )
        pdf.save(path)
    return str(path)


def color(mode):
    page._color_buttons[mode].click()


source = photo_pdf("uzun.pdf", 20)
page._add_paths([source])
wait_analysis(page)
info = page._estimate_info.text()
assert "20 sayfa" in info

# --- renk seçilince ilk tahmin tam incelemeyi beklemez ---
analyzed.clear()
gate.clear()
color("grayscale")
assert headline() == translation("compress.estimate.converting")
wait_for(lambda: page._analysis is not None)
assert page._analysis.page_sample is not None
assert headline().startswith("Tahmini ")
assert page._estimate_info.text() == info
assert shown(page, page._estimate_note) == translation(
    "compress.estimate.preliminary"
)

# --- tam inceleme arkadan gelip tahmini kesinleştirir ---
wait_for(lambda: analyzed)
gate.set()
wait_for(page._is_analysis_complete)
assert analyzed == ["uzun.pdf"]
assert shown(page, page._estimate_note) == translation(
    "compress.estimate.disclaimer"
)

# --- incelenmiş moda dönüş anında; PDF yeniden taranmaz ---
for mode in ("original", "grayscale", "original"):
    color(mode)
    assert page._is_analysis_complete() and headline().startswith("Tahmini ")
wait_analysis(page)
assert analyzed == ["uzun.pdf"]

# --- mod değişince süren inceleme bırakılır, eskisi kaydedilmez ---
gate.clear()
color("black_white")
wait_for(lambda: len(analyzed) == 2)
color("grayscale")
assert page._is_analysis_complete()
wait_analysis(page)
assert set(page._full_analyses) == {ColorMode.ORIGINAL, ColorMode.GRAYSCALE}
gate.set()

# --- dosya değiştiyse saklanan sonuç kullanılmaz ---
photo_pdf("uzun.pdf", 8, quality=90)
color("original")
assert page._analysis is None
wait_for(page._is_analysis_complete)
assert page._analysis.page_count == 8
assert set(page._full_analyses) == {ColorMode.ORIGINAL}


# --- ön inceleme çalışmazsa tam inceleme yine yapılır ---
def broken_quick(*arguments):
    raise RuntimeError("x")


real_quick = Pipeline.quick_analyze
Pipeline.quick_analyze = broken_quick
color("grayscale")
wait_for(page._is_analysis_complete)
assert page._analysis_error is None
Pipeline.quick_analyze = real_quick

# --- ulaşılamayan hedefte inilebilecek boyut ve seçenek söylenir ---
color("original")
pick(page, "custom")
type_into(page._min_dpi_input, "140")
type_into(page._max_dpi_input, "140")
type_into(page._quality_input, "90")
assert shown(page, page._reach_advice) == ""


def forecast(**changes):
    return gw.forecast_compression(
        page._analysis, replace(page._compress_options(), **changes)
    )


page._target_check.setChecked(True)
type_into(page._target_input, "0,001")
smallest = forecast().smallest.estimated_midpoint_bytes
lowered = forecast(
    allow_quality_reduction=True
).smallest.estimated_midpoint_bytes
assert lowered < smallest
option = translation("compress.quality_check")
advice = translation("compress.estimate.smallest")
assert shown(page, page._reach_advice) == " ".join([
    advice.format(size=size(smallest)),
    translation("compress.estimate.lower_quality_insufficient").format(
        size=size(lowered)
    ),
])

# --- kaliteyi düşürmek yetiyorsa seçenek önerilir ama açılmaz ---
type_into(page._target_input, f"{lowered * 1.05 / MB:.4f}")
assert shown(page, page._reach_advice) == " ".join([
    advice.format(size=size(smallest)),
    translation("compress.estimate.lower_quality").format(
        option=option, size=size(lowered)
    ),
])
assert not page._quality_check.isChecked()
page._quality_check.setChecked(True)
assert option not in shown(page, page._reach_advice)

type_into(page._target_input, "50")
assert shown(page, page._reach_advice) == ""
assert not dialogs, dialogs
page.shutdown()
task_runner.wait_for_abandoned_tasks()
"""

CANCEL = r"""
capture_dialogs()
page = new_page()
source = image_pdf("kaynak.pdf")
started = []
release = threading.Event()


def held(path, name, options, report, cancellation):
    started.append(options)
    report(40, translation("compress.stage.compressing"))
    while not (release.is_set() or cancellation.is_cancelled):
        time.sleep(0.01)
    cancellation.raise_if_cancelled()
    return SimpleNamespace(outcome=outcome(), document=document())


gw.compress_pdf = held
overlay = page._busy_overlay
button = overlay._cancel_button


def start():
    started.clear()
    release.clear()
    page._add_paths([source])
    page._on_compress()
    wait_for(lambda: started)


def assert_cancelled():
    wait_run(page)
    assert not dialogs, dialogs
    assert not overlay.isVisible()
    assert page._paths == [source] and page._level() == "strong"
    assert page._name_input.text() == "cikti"
    assert page._compress_button.isEnabled() and page._scroll.isEnabled()


# --- düğme ile iptal; analiz sürerken başlatınca analiz sonra tamamlanır ---
gate.clear()
page._add_paths([source])
pick(page, "strong")
page._name_input.setText("cikti")
start()
assert overlay.isVisible() and button.isVisible()
assert button.text() == translation("busy.cancel")
assert not page._scroll.isEnabled()

# --- ikinci iş başlamaz ---
page._on_compress()
page._compress_button.click()
assert not page._compress_button.isEnabled()
assert len(started) == 1

button.click()
assert button.text() == translation("busy.cancelling")
assert not button.isEnabled()
gate.set()
assert_cancelled()
wait_for(lambda: page._analysis is not None)

# --- Esc ile iptal; düğme sonraki işte yeniden hazır ---
start()
assert button.isEnabled() and button.text() == translation("busy.cancel")
QTest.keyClick(button, Qt.Key.Key_Escape)
assert not button.isEnabled()
assert_cancelled()


# --- sıkıştırma hatası tek pencere açar, tahmin yenilenir ---
def failing(*arguments):
    raise gw.OperationError("corrupt_pdf")


gw.compress_pdf = failing
analyzed.clear()
page._on_compress()
wait_run(page)
wait_analysis(page)
assert [item["body"] for item in dialogs] == [
    translation("op.error.corrupt_pdf")
]
assert analyzed == ["kaynak.pdf"] and page._analysis is not None
"""

SHUTDOWN = r"""
from pdf_reme.presentation.pages import compress_page

capture_dialogs()
source = image_pdf("kaynak.pdf")

# --- analiz sürerken kapanış ---
page = new_page()
gate.clear()
page._add_paths([source])
wait_for(lambda: analyzed)
began = time.time()
page.shutdown()
assert time.time() - began < 4
wait_analysis(page)
assert len(analyzed) == 1
gate.set()

# --- gerçek sıkıştırma ve analiz sürerken kapanış: çıktı kalmaz ---
real_pipeline = Pipeline.compress
running = []


def held(self, source_path, output, options, cancellation=None, progress=None):
    running.append(True)
    while not cancellation.is_cancelled:
        time.sleep(0.01)
    return real_pipeline(
        self, source_path, output, options, cancellation, progress
    )


Pipeline.compress = held
page = new_page()
page._add_paths([source])
page._on_compress()
wait_for(lambda: running)
began = time.time()
page.shutdown()
assert time.time() - began < 4
wait_run(page)
assert_nothing_created()
assert not dialogs, dialogs
Pipeline.compress = real_pipeline

# --- iptali duymayan iş: kapanış takılmaz, iş parçacığı yok edilmez ---
release = threading.Event()
finished = []


def stubborn(*arguments):
    release.wait(30)
    finished.append(True)


gw.compress_pdf = stubborn
compress_page.SHUTDOWN_WAIT_MS = 100
page = new_page()
page._add_paths([source])
page._on_compress()
began = time.time()
page.shutdown()
assert time.time() - began < 4
assert len(task_runner._abandoned) == 1 and not finished
page.deleteLater()
QCoreApplication.processEvents()
threading.Timer(0.3, release.set).start()
task_runner.wait_for_abandoned_tasks()
assert finished and not task_runner._abandoned
QCoreApplication.processEvents()
assert not dialogs, dialogs
"""

OTHER_TOOLS = r"""
from pdf_reme.presentation.pages.merge_page import MergePage

# --- diğer araçlarda iptal düğmesi yok, Esc etkisiz ---
capture_dialogs()
page = MergePage()
page.resize(900, 700)
page.show()
done = []
page._handle_result = done.append
release = threading.Event()
assert page._run_task(lambda: release.wait(30), "bekleyin")
overlay = page._busy_overlay
assert overlay.isVisible() and not overlay._cancel_button.isVisible()
QTest.keyClick(overlay, Qt.Key.Key_Escape)
assert page._runner.is_running
release.set()
wait_run(page)
assert done == [True]

# --- diğer araçların sonuç penceresi boyutu aynı dilde yazar ---
page._show_result(title="t", body="b", documents=[document()])
assert dialogs[0]["details"] is None
assert dialogs[0]["items"][0].detail == "3 sayfa  •  1,0 MB  •  02.01.2026"

# --- ayrıntı satırları ve uzun belge adı pencereye sığar ---
long_name = "Çok uzun bir Türkçe belge adı ğüşıöç " * 6 + ".pdf"


def build(**options):
    dialog = AppDialog(
        None,
        title="t",
        body="b",
        confirm_text="ok",
        items=[DialogItem(name=long_name)],
        **options,
    )
    dialog.ensurePolished()
    dialog.adjustSize()
    return dialog


plain = build()
detailed = build(details=[("Önce", "2,0 MB"), ("Sonra", "1,0 MB")])
assert detailed.width() == plain.width()
assert detailed.height() > plain.height()
texts = [label.text() for label in detailed.findChildren(QLabel)]
assert {"Önce", "2,0 MB", "Sonra", "1,0 MB"} <= set(texts)
(name,) = [
    label
    for label in detailed.findChildren(QLabel)
    if label.toolTip() == long_name
]
assert "…" in name.text()
assert name.fontMetrics().horizontalAdvance(name.text()) <= 350
"""


@pytest.mark.parametrize(
    "scenario",
    [
        FORM,
        ANALYSIS,
        RESULTS,
        COLORS,
        ESTIMATE,
        CANCEL,
        SHUTDOWN,
        OTHER_TOOLS,
    ],
    ids=[
        "form",
        "analysis",
        "results",
        "colors",
        "estimate",
        "cancel",
        "shutdown",
        "other_tools",
    ],
)
def test_compress_page(tmp_path, scenario):
    src_dir = Path(__file__).resolve().parents[2] / "src"

    env = os.environ.copy()
    env["PYTHONPATH"] = str(src_dir)
    env["PDFREME_TEST_DATA"] = str(tmp_path / "pdfreme_test_data")
    env["PDF_REME_DATABASE_URL"] = (
        f"sqlite:///{(tmp_path / 'pdfreme_test.db').as_posix()}"
    )
    env["PYTHONIOENCODING"] = "utf-8"
    env["QT_QPA_PLATFORM"] = "offscreen"

    script = PREAMBLE + COMMON + scenario + "\nprint('SCENARIO OK')"
    result = subprocess.run(
        [sys.executable, "-c", script],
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
