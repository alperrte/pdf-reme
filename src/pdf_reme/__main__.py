import logging
import os
import sys
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QFontDatabase, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from pdf_reme.presentation.icons import use_only_app_icon_fonts
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.widgets.task_runner import (
    TaskRunner,
    wait_for_abandoned_tasks,
)
from pdf_reme.presentation.windows.splash_screen import SplashScreen

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent

# Qt'nin varsayılan DirectWrite yazı tipi listesi ilk metinde ~0,5 sn, Latin
# dışı ilk karakterde 1-2 sn arayüzü dondurur. GDI listesi aynı görünümü
# yüzlerce kat hızlı verir.
_WINDOWS_QT_PLATFORM = "windows:fontengine=gdi"

# Plus Jakarta Sans'ın boşluğu gövde metninde 2 piksele yuvarlanır ve
# kelimeler bitişik görünür.
_EXTRA_WORD_SPACING = 1
# Arayüz tek bir çizimde defalarca Python'a döner ve her seferinde arka plan
# işinin sırasını bırakmasını bekler. Varsayılan 5 ms'lik bekleyişler birikip
# görünür takılma olur.
_THREAD_SWITCH_SECONDS = 0.001


def get_app_icon() -> QIcon:
    icon_path = (
        BASE_DIR
        / "resources"
        / "images"
        / "icon.png"
    )

    original = QPixmap(
        str(icon_path)
    )

    if original.isNull():
        print(
            f"UYARI: Uygulama ikonu bulunamadı: {icon_path}"
        )

        return QIcon()

    # Taskbar üzerinde ikonun biraz daha büyük
    # görünmesi için tasarımı bozmadan kırpıyoruz.
    crop_ratio = 0.12

    crop_x = int(
        original.width()
        * crop_ratio
    )

    crop_y = int(
        original.height()
        * crop_ratio
    )

    cropped_width = (
        original.width()
        - (crop_x * 2)
    )

    cropped_height = (
        original.height()
        - (crop_y * 2)
    )

    cropped = original.copy(
        crop_x,
        crop_y,
        cropped_width,
        cropped_height,
    )

    zoomed = cropped.scaled(
        256,
        256,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )

    return QIcon(
        zoomed
    )


def load_stylesheet(
    app: QApplication,
) -> None:
    qss_path = (
        BASE_DIR
        / "resources"
        / "styles"
        / "app.qss"
    )

    if not qss_path.exists():
        print(
            f"UYARI: QSS bulunamadı: {qss_path}"
        )

        return

    stylesheet = qss_path.read_text(
        encoding="utf-8"
    )

    app.setStyleSheet(
        stylesheet
    )


def load_fonts() -> None:
    fonts_dir = (
        BASE_DIR
        / "resources"
        / "fonts"
    )

    # Dördü de "Plus Jakarta Sans" ailesindendir; kalınlık font-weight
    # ile seçilir (bkz. app.qss başındaki not).
    font_files = [
        "PlusJakartaSans-Regular.ttf",
        "PlusJakartaSans-Medium.ttf",
        "PlusJakartaSans-SemiBold.ttf",
        "PlusJakartaSans-Bold.ttf",
    ]

    for font_file in font_files:
        font_path = fonts_dir / font_file

        if font_path.exists():
            QFontDatabase.addApplicationFont(
                str(font_path)
            )
        else:
            print(
                f"UYARI: Font bulunamadı: {font_path}"
            )

    app_font = QApplication.font()
    app_font.setWordSpacing(_EXTRA_WORD_SPACING)
    QApplication.setFont(app_font)


def load_backend() -> None:
    """Ağır modülleri (veritabanı, PDF kütüphaneleri) yükler ve veritabanını açar."""
    from pdf_reme.presentation import backend_gateway

    backend_gateway.initialize()

    try:
        backend_gateway.delete_expired_trash()

    # Çöp temizliği aksarsa bir sonraki açılışta denenir; uygulama açılır.
    except Exception:
        logger.exception("Süresi dolan çöp belgeleri silinemedi")


class Startup(QObject):
    """Açılış ekranı görünürken uygulamayı yükler, ikisi de bitince pencereyi açar."""

    def __init__(self, app: QApplication) -> None:
        super().__init__(app)

        self._app = app
        self._window: QWidget | None = None
        self._splash_finished = False

        # Olay döngüsünde yutulmasın diye çıkışta yeniden yükseltilir.
        self.error: Exception | None = None

        self._splash = SplashScreen()
        self._splash.finished.connect(self._on_splash_finished)

        self._loader = TaskRunner(self)
        self._loader.succeeded.connect(self._build_window)
        self._loader.errored.connect(self._fail)

    def begin(self) -> None:
        self._splash.show()
        self._loader.run(load_backend)

    def _build_window(self, _result: object) -> None:
        try:
            from pdf_reme.presentation.windows.main_window import MainWindow

            self._window = MainWindow()

        # Yuva sınırı: hata kaybolmasın, uygulama penceresiz asılı kalmasın.
        except Exception as error:  # noqa: BLE001
            self._fail(error)
            return

        self._show_window()

    def _on_splash_finished(self) -> None:
        self._splash_finished = True
        self._show_window()

    def _show_window(self) -> None:
        if self._window is None or not self._splash_finished:
            return

        self._window.show()
        self._splash.close()

    def _fail(self, error: Exception) -> None:
        self.error = error
        self._splash.close()
        self._app.exit(1)


def main() -> int:
    sys.setswitchinterval(_THREAD_SWITCH_SECONDS)

    if sys.platform == "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", _WINDOWS_QT_PLATFORM)

    app = QApplication(
        sys.argv
    )

    app.setStyle(
        "Fusion"
    )

    app.setApplicationName(
        "PDF-REME"
    )

    app.setOrganizationName(
        "PDF-REME"
    )

    app.setApplicationDisplayName(
        "PDF-REME"
    )

    use_only_app_icon_fonts()
    load_fonts()

    theme_manager = get_theme_manager()

    theme_manager.apply_palette(
        app
    )

    app.setWindowIcon(
        get_app_icon()
    )

    load_stylesheet(
        app
    )

    startup = Startup(app)
    startup.begin()

    exit_code = app.exec()
    # Kapanışta durmayan iş, yarım dosya bırakmadan bitsin.
    wait_for_abandoned_tasks()

    if startup.error is not None:
        raise startup.error

    return exit_code


if __name__ == "__main__":
    raise SystemExit(
        main()
    )