"""Düzenleyicinin gerçek belgeyle uçtan uca kullanımı ve ekran görüntüleri:

    python research/v2_17/editor_demo.py <gerçek.pdf> <boş klasör>

Uygulama geçici bir profilde, gerçek pencere ve tuşlarla kullanılır. Çıktılar
QtPdf ve Windows.Data.Pdf ile yeniden çizilip kaynakla karşılaştırılır."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).parents[2]
_HARNESS = _ROOT / "tests/integration/editor_app.py"
_PATHS = (
    _ROOT / "src",
    _ROOT,
    _ROOT / "tests/integration",
    _ROOT / "scripts",
    _ROOT / "research/v2_00",
    _ROOT / "research/v2_17",
)
_WORD, _NEW_WORD = "Hydrate", "metan"
_ADDED = "Yeni ışık notu: ğüşiöç İĞÜŞIÖÇ"
_QUERY = "gas hydrate"
_USAGE = "kullanim.json"
_WIDTH = 1190
_SCALE = 2.0
_REDUCED = 6
_SMALL_DIFFERENCE = 48


def _target() -> Path:
    return Path(os.environ["PDF_REME_DEMO_FOLDER"])


def _shot(app, name: str, popup=None) -> None:
    """Açılır menü ayrı penceredir; ekrandaki yerine çizilir."""
    from PySide6.QtGui import QPainter

    app.pause(0.4)
    picture = app.window.grab()

    if popup is not None:
        painter = QPainter(picture)
        painter.drawPixmap(
            app.window.mapFromGlobal(popup.pos()), popup.grab()
        )
        painter.end()

    picture.save(str(_target() / name))


def _prepare(theme: str = "light", language: str = "tr") -> None:
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication

    import pdf_reme.__main__ as entry
    from pdf_reme.presentation import app_settings
    from pdf_reme.presentation.i18n import get_language_manager
    from pdf_reme.presentation.icons import use_only_app_icon_fonts
    from pdf_reme.presentation.theme import get_theme_manager

    use_only_app_icon_fonts()
    fonts = entry.BASE_DIR / "resources" / "fonts"

    for font in fonts.rglob("Liberation*.ttf"):
        QFontDatabase.addApplicationFont(str(font))

    app_settings.set_theme_animation(False)
    app_settings.set_language_animation(False)
    get_language_manager().set_language(language)
    get_theme_manager().set_theme(theme)
    get_theme_manager().apply_palette(QApplication.instance())


def _report(app, language: str) -> Path:
    from screenshot_samples import build_field_report

    names = {"tr": "Vadi Raporu.pdf", "en": "Valley Report.pdf"}
    path = app.folder / names[language]
    build_field_report(path, language)

    return path


def _at(app, page, x, y):
    from pdf_reme.domain.document.geometry import Point

    return app.view._place_of(app.state.pages[page]).map(Point(x, y))


def _image_bounds(app, page, index):
    app.wait(lambda: app.view.analysis_of(page), "sayfa çözümlemesi")
    image = app.view.analysis_of(page).images[index]

    return image.placement.outline.bounds


def _edges(box) -> tuple[float, ...]:
    return box.left, box.bottom, box.right, box.top


def _line_box(app, page, text):
    glyph = app.find(page, text).glyphs[0]
    lines = app.layout(page).lines

    return _edges(next(line.box for line in lines if glyph in line.glyphs))


def _keys(app, key, condition) -> int:
    from editor_app import CTRL

    steps = 0

    while condition():
        app.key(key, CTRL)
        app.settle()
        steps += 1

    return steps


def edit_real_document(app) -> None:
    from editor_app import CTRL
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from screenshot_samples import _badge
    from test_editor_daily_use import _matches, _search

    from pdf_reme.presentation.editor import image_editing
    from pdf_reme.presentation.editor.page_view import Tool

    _prepare()
    folder = _target()
    source = folder / "01-original.pdf"
    app.open(source)
    workspace, view = app.workspace, app.view
    first, second, *_ = original_order = app.order

    # Ara, üçüncü sonuca git, kopyala.
    _search(app, _QUERY)
    found = _matches(app)
    workspace._list_results(True)
    app.key(Qt.Key.Key_F3)
    app.key(Qt.Key.Key_F3)
    assert workspace.search.active_index == 2
    _shot(app, "search-results.png")
    app.key(Qt.Key.Key_Escape)
    app.key(Qt.Key.Key_C, CTRL)
    copied = QApplication.clipboard().text()
    assert copied.lower() == _QUERY

    # Metni değiştir, yeni metin ekle.
    app.go_to(0)
    changed = {0: [_line_box(app, first, _WORD)], 1: []}
    workspace.choose_tool(Tool.EDIT)
    app.replace_word(first, _WORD, _NEW_WORD)
    assert _NEW_WORD in app.text(first)
    changed[0].append(_line_box(app, first, _NEW_WORD))
    app.go_to(1)
    workspace.choose_tool(Tool.ADD)
    app.click(_at(app, second, 60, 765))
    app.type(_ADDED)
    app.key(Qt.Key.Key_Return, CTRL)
    app.settle()
    assert _ADDED in app.text(second)
    changed[1].append(_line_box(app, second, _ADDED))

    # Görsel ekle, taşı, boyutlandır.
    picture = app.folder / "damga.png"
    _badge("DEMO").save(str(picture))
    image_editing.pick_image = lambda _: picture
    count = len(view.analysis_of(second).images)
    workspace.choose_tool(Tool.IMAGE)
    app.settle()
    app.drag(_at(app, second, 400, 782), _at(app, second, 490, 750))
    app.settle()
    app.key(Qt.Key.Key_Return)
    app.settle()
    box = _image_bounds(app, second, count)
    middle = ((box.left + box.right) / 2, (box.bottom + box.top) / 2)
    app.drag(
        _at(app, second, *middle), _at(app, second, middle[0] + 30, middle[1])
    )
    app.settle()
    box = _image_bounds(app, second, count)
    app.drag(
        _at(app, second, box.right, box.bottom),
        _at(app, second, box.right + 30, box.bottom - 10),
    )
    app.settle()
    changed[1].append(_edges(_image_bounds(app, second, count)))
    _shot(app, "mixed-editing.png")
    app.key(Qt.Key.Key_Escape)
    app.save_in(folder, "02-text-and-image-edited")

    # Sayfaları döndür ve sırala; arama yeni hali göstersin.
    workspace.strip.pages.select_rows([2])
    workspace.rotate(90)
    app.settle()
    workspace.strip.pages.select_rows([3])
    workspace.nudge(-1)
    app.settle()
    final_order = app.order
    _search(app, _QUERY)
    refreshed = _matches(app)
    assert len(refreshed) == len(found) - 1
    app.key(Qt.Key.Key_Escape)
    app.key(Qt.Key.Key_Escape)
    app.save_in(folder, "03-mixed-operations")

    undone = _keys(app, Qt.Key.Key_Z, lambda: app.state.can_undo)
    assert app.order == original_order
    app.save_in(folder, "04-undo-restored")
    redone = _keys(app, Qt.Key.Key_Y, lambda: app.state.can_redo)
    assert undone == redone and app.order == final_order
    saved = app.save_in(folder, "05-final-output")
    app.open(saved)
    _search(app, _QUERY)
    assert _matches(app) == refreshed
    (folder / _USAGE).write_text(
        json.dumps(
            {
                "aranan": _QUERY,
                "bulunan": len(found),
                "düzenleme sonrası bulunan": len(refreshed),
                "panoya kopyalanan": copied,
                "geri alınan adım": undone,
                "yinelenen adım": redone,
                "değişen alanlar": changed,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def show_turkish(app) -> None:
    """Türkçe arama, seçim, pano, sağ tık menüsü, kısayollar ve ayarlar."""
    from editor_app import CTRL
    from PySide6.QtCore import QPointF, Qt, QTimer
    from PySide6.QtWidgets import QApplication
    from test_editor_daily_use import _matches, _search

    _prepare()
    app.open(_report(app, "tr"))
    workspace = app.workspace
    workspace._list_results(True)
    _search(app, "YILI")
    assert not _matches(app)
    _search(app, "YIL")
    assert [match for _, match in _matches(app)] == ["yıl", "Yıl"]
    _shot(app, "turkish-search.png")
    app.key(Qt.Key.Key_Escape)
    app.key(Qt.Key.Key_Escape)
    workspace._list_results(False)

    # Fareyle birden çok satır seçilir.
    page = app.go_to(0)
    start = app.area(page, app.find(page, "Gözlem noktaları"))
    end = app.area(page, app.find(page, "karşılaştırıldı"))
    app.drag(
        QPointF(start.left() + 1, start.center().y()),
        QPointF(end.right() - 1, end.center().y()),
    )
    _shot(app, "text-selection.png")
    place = end.center().toPoint()
    workspace._show_content_menu(
        app.view.viewport().mapToGlobal(place), None
    )
    app.pause()
    menu = QApplication.activePopupWidget()
    _shot(app, "context-menu.png", menu)
    menu.close()

    # Kopyalanan metin başka sayfaya yapıştırılır.
    app.key(Qt.Key.Key_C, CTRL)
    assert QApplication.clipboard().text().count("\n") == 1
    app.key(Qt.Key.Key_Escape)
    page = app.go_to(2)
    app.wait(lambda: app.view.analysis_of(page), "sayfa çözümlemesi")
    app.key(Qt.Key.Key_V, CTRL)
    app.settle()
    _shot(app, "clipboard.png")
    app.key(Qt.Key.Key_Escape)
    app.answer_leaving("discard")

    def grab_shortcuts() -> None:
        window = app.qt.activeModalWidget()
        _shot(app, "keyboard-shortcuts.png", window)
        window.close()

    QTimer.singleShot(500, grab_shortcuts)
    app.key(Qt.Key.Key_F1)
    app.window.show_page("settings")
    _shot(app, "beta-settings.png")


def show_dark(app) -> None:
    from test_editor_daily_use import _search

    _prepare(theme="dark")
    app.open(_report(app, "tr"))
    app.workspace._list_results(True)
    _search(app, "patika")
    _shot(app, "dark-theme.png")


def show_english(app) -> None:
    from PySide6.QtCore import Qt
    from test_editor_daily_use import _search

    _prepare(language="en")
    app.open(_report(app, "en"))
    _search(app, "trail")
    app.key(Qt.Key.Key_Escape)
    _shot(app, "english-editor.png")
    # Dar pencerede paneller içeriği örtmeden açılır.
    app.window.resize(app.window.minimumSize())
    _search(app, "trail")
    _shot(app, "small-window.png")


def _start(name: str, folder: Path, profile: Path) -> subprocess.Popen:
    profile.mkdir()
    environment = {
        **os.environ,
        **dict.fromkeys(
            ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"), str(profile)
        ),
        "PDF_REME_DATABASE_URL": f"sqlite:///{(profile / 't.db').as_posix()}",
        "PDF_REME_DEMO_FOLDER": str(folder),
        "PYTHONPATH": os.pathsep.join(map(str, _PATHS)),
        "PYTHONUTF8": "1",
        "QT_QPA_PLATFORM": "offscreen",
    }

    return subprocess.Popen(
        [sys.executable, str(_HARNESS), Path(__file__).stem, name, str(profile)],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )


def _renders(path: Path) -> dict[str, list]:
    from editing_poc.engines import render_qt, render_windows
    from pypdf import PdfReader

    pages = range(len(PdfReader(path).pages))

    return {
        "QtPdf": [render_qt(path, page, _SCALE)[..., :3] for page in pages],
        "Windows.Data.Pdf": render_windows(path, _WIDTH),
    }


def _compare(folder: Path) -> dict[str, bool]:
    import numpy as np
    from editing_poc.engines import image_difference
    from editing_poc.matrices import Box
    from PIL import Image
    from pypdf import PdfReader

    original, edited, mixed, undone, final = (
        folder / f"{name}.pdf"
        for name in (
            "01-original",
            "02-text-and-image-edited",
            "03-mixed-operations",
            "04-undo-restored",
            "05-final-output",
        )
    )
    changed = json.loads((folder / _USAGE).read_text(encoding="utf-8"))
    boxes = {
        int(page): [Box(*box) for box in places]
        for page, places in changed["değişen alanlar"].items()
    }
    height = float(PdfReader(original).pages[0].mediabox.height)
    drawn = {
        path: _renders(path) for path in (original, edited, mixed, undone, final)
    }
    checks = {}

    for engine, before in drawn[original].items():
        after = drawn[edited][engine]

        for page, old in enumerate(before):
            result = image_difference(old, after[page], boxes.get(page, ()), height)
            checks[
                f"{engine}: 02 sayfa {page + 1}, alan içinde "
                f"{result.changed_inside}, dışında {result.changed_outside}"
            ] = not result.changed_outside and bool(
                result.changed_inside
            ) == (page in boxes)

        def same(path, other, engine=engine):
            pairs = zip(drawn[path][engine], drawn[other][engine], strict=True)
            return all(np.array_equal(*pair) for pair in pairs)

        checks[f"{engine}: 04 = 01"] = same(undone, original)
        checks[f"{engine}: 05 = 03"] = same(final, mixed)
        checks[f"{engine}: 03'te taşınan sayfa aynı"] = np.array_equal(
            drawn[mixed][engine][2], after[3]
        )

    upright, turned = PdfReader(edited).pages[2], PdfReader(mixed).pages[3]
    checks["03'te döndürülen sayfanın içeriği aynı, yönü 90°"] = (
        upright.get_contents().get_data() == turned.get_contents().get_data()
        and turned.rotation == upright.rotation + 90
    )
    # Harf kenarları yatay ve dikey yazıda ayrı yumuşatılır; küçültülmüş
    # görüntüler karşılaştırılır.
    small = [
        np.asarray(Image.fromarray(np.ascontiguousarray(pixels)).reduce(_REDUCED))
        for pixels in (
            np.rot90(drawn[edited]["QtPdf"][2], -1),
            drawn[mixed]["QtPdf"][3],
        )
    ]
    largest = int(np.abs(small[0].astype(np.int16) - small[1]).max())
    checks[f"QtPdf: döndürülen sayfa, aynı sayfanın dönmüş hali ({largest})"] = (
        largest < _SMALL_DIFFERENCE
    )

    for page in boxes:
        pair = [drawn[path]["QtPdf"][page] for path in (original, edited)]
        Image.fromarray(np.concatenate(pair, axis=1)).save(
            folder / f"once-sonra-sayfa-{page + 1}.png"
        )

    return checks


def main(document: Path, folder: Path) -> int:
    sys.path[:0] = map(str, _PATHS)
    original = folder / "01-original.pdf"
    shutil.copyfile(document, original)
    digest = hashlib.sha256(original.read_bytes()).digest()
    scenarios = (edit_real_document, show_turkish, show_dark, show_english)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        running = [
            _start(scenario.__name__, folder, Path(work) / scenario.__name__)
            for scenario in scenarios
        ]
        outputs = [process.communicate()[0] for process in running]

    checks = {
        scenario.__name__: "SCENARIO OK" in output
        for scenario, output in zip(scenarios, outputs, strict=True)
    }

    if not all(checks.values()):
        print(*outputs, sep="\n")
        return 1

    checks["kaynak dosya değişmedi"] = (
        hashlib.sha256(original.read_bytes()).digest() == digest
    )
    checks |= _compare(folder)
    (folder / "kontroller.json").write_text(
        json.dumps(checks, ensure_ascii=False, indent=2, default=bool),
        encoding="utf-8",
    )

    for name, passed in checks.items():
        print("PASS" if passed else "FAIL", name)

    return not all(checks.values())


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
