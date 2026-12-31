"""Uygulamanın açılışı: ekran sırası, tembel sayfalar ve açılış hataları.

Her senaryo gerçek `main()` işlevini ayrı süreçte, geçici kullanıcı
klasörüyle çalıştırır.
"""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[2] / "src"

PREAMBLE = r"""
import os
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication

home = Path(os.environ["USERPROFILE"])
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(
    QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(home / "ini")
)

import pdf_reme.__main__ as program

# Pencere açılınca otomatik güncelleme denetimi ağa çıkmasın.
from pdf_reme.presentation import app_settings

app_settings.set_auto_update_check(False)
assert Path(QSettings().fileName()).is_relative_to(home / "ini")


def windows():
    from pdf_reme.presentation.windows.main_window import MainWindow

    return [
        w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow)
    ]


def when_open(action):
    def poll():
        if "pdf_reme.presentation.windows.main_window" in sys.modules:
            for window in windows():
                if window.isVisible():
                    timer.stop()
                    try:
                        action(window)
                    except BaseException as error:
                        failures.append(error)
                    window.close()
                    QApplication.quit()

    timer.timeout.connect(poll)
    timer.start(20)


failures = []
original_begin = program.Startup.begin


def begin(self):
    global timer, startup
    timer, startup = QTimer(self), self
    original_begin(self)
    before_start(self)


program.Startup.begin = begin
"""


def _run(scenario: str, home: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(
        USERPROFILE=str(home),
        HOME=str(home),
        QT_QPA_PLATFORM="offscreen",
        PYTHONIOENCODING="utf-8",
        PYTHONPATH=str(SRC_DIR),
    )

    return subprocess.run(
        [sys.executable, "-c", PREAMBLE + scenario],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )


def _run_ok(scenario: str, home: Path) -> None:
    result = _run(scenario + "\nprint('SCENARIO OK')", home)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SCENARIO OK" in result.stdout


def _schema_version(database: Path) -> int:
    with closing(sqlite3.connect(database)) as connection:
        return connection.execute("PRAGMA user_version").fetchone()[0]


def test_main_window_replaces_splash_and_builds_pages_on_demand(tmp_path):
    # Ön sürüm, kararlı kurulumun verisine dokunmaz.
    stable = tmp_path / "Documents" / "PDF-REME"
    stable.mkdir(parents=True)
    (stable / "belge.txt").write_text("kararlı", encoding="utf-8")

    _run_ok(
        r"""
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.theme import get_theme_manager


def check(window):
    from pdf_reme.presentation.windows.main_window import PAGE_CLASSES

    assert startup._splash_finished
    assert not startup._splash.isVisible()
    assert (home / "Documents/PDF-REME Preview").is_dir()
    assert window.windowTitle() == "PDF-REME Preview"
    settings_file = Path(QSettings().fileName())
    assert settings_file.is_relative_to(home / "ini/PDF-REME Preview")

    # Arka plan işleri arayüzü varsayılandan (5 ms) kısa bekletir.
    assert sys.getswitchinterval() < 0.005

    # Açılışta yalnızca görünen sayfa kurulur.
    assert list(window._pages) == ["dashboard"]

    # İkonlar tema değişmeden de yerindedir.
    for key, button in window.sidebar._buttons.items():
        assert not button.icon().isNull(), key

    # Sonradan kurulan sayfa geçerli dil ve temayla gelir.
    get_language_manager().set_language("en")
    window._apply_theme("dark")
    window.show_page("merge")
    assert window.page_stack.currentWidget() is window._pages["merge"]
    assert window._root.property("theme") == "dark"
    english = {
        label.text() for label in window._pages["merge"].findChildren(QLabel)
    }
    assert get_language_manager().tr("sidebar.nav.merge") in english, english

    # Aynı sayfa ikinci kez kurulmaz; hepsi açılabilir.
    merge = window._pages["merge"]
    for key in PAGE_CLASSES:
        window.show_page(key)
    assert window._pages["merge"] is merge

    # Tema yeniden uygulanınca yeni bir ikon ortaya çıkmaz: eksik kalan yoktur.
    def without_icon():
        return [b for b in window.findChildren(QAbstractButton) if b.icon().isNull()]

    missing = without_icon()
    window._apply_theme("dark")
    assert without_icon() == missing
    assert window.page_stack.count() == len(PAGE_CLASSES)


from PySide6.QtWidgets import QAbstractButton, QLabel


def before_start(self):
    assert self._splash.isVisible()
    when_open(check)


assert program.main() == 0
assert not failures, failures
""",
        tmp_path,
    )

    assert [path.name for path in stable.iterdir()] == ["belge.txt"]
    assert (stable / "belge.txt").read_text(encoding="utf-8") == "kararlı"
    preview = tmp_path / "Documents/PDF-REME Preview"
    assert _schema_version(preview / "database/pdf_reme.db") == 1


def test_newer_database_stops_with_a_message_and_stays_unchanged(tmp_path):
    database = tmp_path / "newer.db"

    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA user_version = 99")

    before = database.read_bytes()

    _run_ok(
        r"""
from PySide6.QtWidgets import QMessageBox

from pdf_reme.presentation.i18n import get_language_manager

os.environ["PDF_REME_DATABASE_URL"] = f"sqlite:///{(home / 'newer.db').as_posix()}"
messages = []
QMessageBox.critical = lambda parent, title, body: messages.append(title)


def before_start(self):
    pass


assert program.main() == 1
assert messages == [get_language_manager().tr("app.newer_database_title")]
""",
        tmp_path,
    )

    assert database.read_bytes() == before


def test_splash_words_keep_their_four_colors_and_fit_the_card(tmp_path):
    _run_ok(
        r"""
from PySide6.QtGui import QPalette

from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.windows import splash_screen

WORDS_WIDTH = splash_screen._CARD_WIDTH - 2 * splash_screen._CARD_MARGIN


def before_start(self):
    try:
        for theme in ("light", "dark"):
            for language in ("tr", "en"):
                get_theme_manager().set_theme(theme)
                get_language_manager().set_language(language)
                splash = splash_screen.SplashScreen()

                colors = set()
                for label in splash._word_labels:
                    label.ensurePolished()
                    colors.add(label.palette().color(QPalette.WindowText).name())
                assert len(colors) == 4, (theme, language, colors)

                first, *_, last = splash._word_final_rects
                # Kelimeler kenarlara yapışmaz: iki yanda da pay kalır.
                assert first.left() >= 8, (theme, language, first)
                assert last.right() + 8 <= WORDS_WIDTH, (theme, language, last)
    except BaseException as error:
        failures.append(error)
    when_open(lambda window: None)


assert program.main() == 0
assert not failures, failures
""",
        tmp_path,
    )


def test_startup_does_not_import_heavy_modules_before_the_splash(tmp_path):
    _run_ok(
        r"""
heavy = {"sqlalchemy", "pypdf", "pikepdf", "PIL", "numpy", "cv2", "alembic"}


def before_start(self):
    failures.extend(heavy & before)
    when_open(lambda window: None)


before = set(sys.modules)
assert program.main() == 0
assert not failures, failures
# İşlem kütüphaneleri ancak ilgili araç çalışınca yüklenir.
assert not {"numpy", "cv2", "uharfbuzz"} & set(sys.modules)
""",
        tmp_path,
    )


def test_backend_error_is_reported_instead_of_hanging(tmp_path):
    result = _run(
        r"""
def before_start(self):
    pass


def broken():
    raise RuntimeError("veritabanı açılamadı")


program.load_backend = broken
program.main()
""",
        tmp_path,
    )

    assert result.returncode != 0
    assert "RuntimeError: veritabanı açılamadı" in result.stderr


def test_window_error_is_reported_instead_of_hanging(tmp_path):
    result = _run(
        r"""
def before_start(self):
    import pdf_reme.presentation.windows.main_window as module

    def broken():
        raise RuntimeError("pencere kurulamadı")

    module.MainWindow = broken


program.main()
""",
        tmp_path,
    )

    assert result.returncode != 0
    assert "RuntimeError: pencere kurulamadı" in result.stderr
