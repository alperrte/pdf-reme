"""Sitenin ve README'nin ekran görüntülerini gerçek uygulamadan üretir.

    venv/Scripts/python.exe scripts/capture_screenshots.py [--only edit,bates]

Arayüz değiştiğinde yeniden çalıştırmak yeterlidir. Ön sürümün görüntüleri ayrı
klasöre yazılır; kararlı sürümü anlatan görüntülerin yerine geçmez. Uygulama geçici bir veri
klasörüyle ve uydurma belgelerle açılır; kullanıcının kütüphanesine, ayarlarına
ve veritabanına dokunulmaz.
"""

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "website" / "public" / "screens"
PREVIEW_OUTPUT = OUTPUT / "preview"
WINDOW_SIZE = (1440, 900)
IMAGE_WIDTHS = (800, 1600, 2400)
WEBP_QUALITY = 86
SETTLE_SECONDS = 1.6
LONG_SETTLE_SECONDS = 5.0
SCAN_WIDTH = 1100
LANGUAGES = ("tr", "en")
DARK_SCREENS = ("dashboard", "edit")
# Ekranda yalnızca nokta olarak görünür.
SAMPLE_PASSWORD = "ornek-parola"
# Düzenleyicinin görüntüsünde 2. sayfaya yazılan not.
EDITED_PAGE = 1
NOTE = {"tr": "Kontrol edildi: Ayşe Yılmaz", "en": "Checked by: Alice Young"}
NOTE_POSITION = (0.5, 0.68)
EDITOR_TIMEOUT_SECONDS = 20


def _pump(app, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)


def _prepare_library(gateway, samples: dict[str, Path]) -> None:
    gateway.import_documents([str(path) for path in samples.values()])
    documents = {
        Path(item.display_name).stem: item for item in gateway.fetch_library_documents()
    }
    for key in ("report", "slides"):
        gateway.toggle_favorite(documents[samples[key].stem].id)
    for key in ("budget", "scan", "contract", "report"):
        gateway.mark_as_opened(documents[samples[key].stem].id)


def _save_scan_pair(gateway, scan: Path, target: Path) -> None:
    """Sitedeki önce/sonra karşılaştırması: programın kendi çıktısı."""
    from PIL import Image

    from pdf_reme.application.enhancement.options import ScanEnhancementOptions

    session = gateway.EnhancementPreview(str(scan))
    preview = session.render(1, ScanEnhancementOptions())
    session.close()
    for name, image in (("before", preview.before), ("after", preview.after)):
        page = Image.frombytes("RGB", (image.width, image.height), bytes(image.data))
        page.thumbnail((SCAN_WIDTH, SCAN_WIDTH * 2), Image.Resampling.LANCZOS)
        page.save(target / f"scan-{name}.webp", quality=WEBP_QUALITY, method=6)


def _open_screens(window, samples: dict[str, Path], wanted: set[str]) -> None:
    def paths(*keys: str) -> list[str]:
        return [str(samples[key]) for key in keys]

    inputs = {
        "merge": ("report", "contract", "photos"),
        "convert": ("notes", "slides", "budget"),
        "split": ("report",),
        "compress": ("photos", "scan", "report"),
        "enhance": ("scan",),
        "bates": ("contract", "photos"),
        "security": ("contract",),
    }
    for page, keys in inputs.items():
        if page in wanted:
            window._page(page)._add_paths(paths(*keys))
    if "edit" in wanted:
        window._page("edit")._open_source(str(samples["report"]))
    if "split" in wanted:
        window._page("split")._pages_input.setText("2-4")
    if "bates" in wanted:
        window._page("bates")._settings.prefix_input.setText("DOS-")
    if "security" in wanted:
        security = window._page("security")
        security._enc_password.setText(SAMPLE_PASSWORD)
        security._enc_confirm.setText(SAMPLE_PASSWORD)


def _write_note(app, editor, text: str) -> None:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtTest import QTest

    from pdf_reme.presentation.editor.page_view import Tool

    def finish_work() -> None:
        end = time.monotonic() + EDITOR_TIMEOUT_SECONDS
        while editor.has_running_work() and time.monotonic() < end:
            _pump(app, 0.05)
        _pump(app, SETTLE_SECONDS)

    finish_work()
    editor.workspace._show_position(EDITED_PAGE)
    editor.workspace.choose_tool(Tool.ADD)
    finish_work()
    view = editor.workspace.view
    page = view._page_rect(EDITED_PAGE)
    x, y = NOTE_POSITION
    place = QPointF(page.x() + page.width() * x, page.y() + page.height() * y)
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=place.toPoint())
    for letter in text:
        app.sendEvent(view.input, QKeyEvent(
            QEvent.Type.KeyPress, 0, Qt.KeyboardModifier.NoModifier, letter
        ))
    finish_work()


def _capture(language: str, theme: str, wanted: set[str], home: Path) -> None:
    """Tek dil ve tema için ekranları çeker; ayrı bir süreçte çalışır."""
    from PIL import Image
    from PySide6.QtCore import QSettings
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication
    from screenshot_samples import build_samples

    from pdf_reme.presentation.app_info import APP_VERSION
    from pdf_reme.shared import semver
    from pdf_reme.shared.paths import app_paths

    app_paths.get_app_data_dir = lambda: home / "data"
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(home / "settings")
    )

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setOrganizationName("PDF-REME-SCREENSHOTS")
    app.setApplicationName("PDF-REME-SCREENSHOTS")
    if not Path(QSettings().fileName()).is_relative_to(home):
        raise SystemExit("Ayarlar geçici klasöre yönlenmedi")

    import pdf_reme.__main__ as entry
    from pdf_reme.presentation import app_settings, backend_gateway
    from pdf_reme.presentation.i18n import get_language_manager
    from pdf_reme.presentation.icons import use_only_app_icon_fonts
    from pdf_reme.presentation.theme import get_theme_manager
    from pdf_reme.presentation.windows.main_window import MainWindow

    use_only_app_icon_fonts()
    entry.load_fonts()
    for font in (entry.BASE_DIR / "resources" / "fonts").rglob("Liberation*.ttf"):
        QFontDatabase.addApplicationFont(str(font))
    entry.load_stylesheet(app)
    app_settings.set_auto_update_check(False)
    app_settings.set_language_animation(False)
    get_language_manager().set_language(language)
    get_theme_manager().set_theme(theme)
    get_theme_manager().apply_palette(app)

    documents = home / "samples"
    documents.mkdir(parents=True)
    samples = build_samples(documents, language)
    backend_gateway.initialize()
    _prepare_library(backend_gateway, samples)

    window = MainWindow()
    window.resize(*WINDOW_SIZE)
    window.show()
    _pump(app, SETTLE_SECONDS)
    _open_screens(window, samples, wanted)
    _pump(app, LONG_SETTLE_SECONDS)
    if "edit" in wanted:
        window.show_page("edit")
        _write_note(app, window._page("edit"), NOTE[language])

    is_preview = semver.require(APP_VERSION).is_prerelease
    target = (PREVIEW_OUTPUT if is_preview else OUTPUT) / language
    target.mkdir(parents=True, exist_ok=True)
    if "enhance" in wanted:
        _save_scan_pair(backend_gateway, samples["scan"], target)
    for name in sorted(wanted):
        window.show_page(name)
        _pump(app, SETTLE_SECONDS)
        source = home / f"{name}.png"
        window.grab().save(str(source))
        suffix = "-dark" if theme == "dark" else ""
        with Image.open(source) as shot:
            for width in IMAGE_WIDTHS:
                height = round(shot.height * width / shot.width)
                shot.convert("RGB").resize(
                    (width, height), Image.Resampling.LANCZOS
                ).save(
                    target / f"{name}{suffix}-{width}.webp",
                    quality=WEBP_QUALITY, method=6,
                )
    sys.stdout.flush()
    # Arka plan önizlemeleri beklenmez; geçici süreç burada biter.
    os._exit(0)


# Ayarlar ekranı yok: veri klasörünün yolunu gösterir.
SCREENS = (
    "dashboard", "library", "edit", "convert", "merge", "split", "compress",
    "enhance", "bates", "security",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", help="virgülle ayrılmış ekran adları")
    parser.add_argument("--child", nargs=3, help=argparse.SUPPRESS)
    options = parser.parse_args()
    wanted = set(options.only.split(",")) if options.only else set(SCREENS)

    if options.child:
        language, theme, home = options.child
        _capture(language, theme, wanted, Path(home))

    if unknown := wanted - set(SCREENS):
        parser.error(f"bilinmeyen ekran: {', '.join(sorted(unknown))}")

    runs = [(language, "light", wanted) for language in LANGUAGES]
    if dark := wanted & set(DARK_SCREENS):
        runs += [(language, "dark", dark) for language in LANGUAGES]

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        processes = []
        for language, theme, screens in runs:
            home = Path(folder) / f"{language}-{theme}"
            home.mkdir()
            environment = os.environ | {
                "USERPROFILE": str(home),
                "QT_QPA_PLATFORM": "offscreen",
                "QT_SCALE_FACTOR": "2",
                "PYTHONPATH": os.environ.get("PDFREME_SOURCE", str(ROOT / "src")),
            }
            processes.append(subprocess.Popen(
                [sys.executable, __file__, "--only", ",".join(sorted(screens)),
                 "--child", language, theme, str(home)],
                env=environment,
            ))
        return max(process.wait() for process in processes)


if __name__ == "__main__":
    sys.exit(main())
