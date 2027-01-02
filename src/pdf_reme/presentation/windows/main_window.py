from PySide6.QtCore import (
    QPointF,
    QSize,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.presentation import app_settings, backend_gateway
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.pages.bates_page import BatesPage
from pdf_reme.presentation.pages.compress_page import CompressPage
from pdf_reme.presentation.pages.convert_page import (
    ConvertPage,
    PdfToImagesPage,
)
from pdf_reme.presentation.pages.dashboard_page import DashboardPage
from pdf_reme.presentation.pages.edit_page import EditPage
from pdf_reme.presentation.pages.enhance_page import EnhancePage
from pdf_reme.presentation.pages.favorites_page import FavoritesPage
from pdf_reme.presentation.pages.library_page import LibraryPage
from pdf_reme.presentation.pages.merge_page import MergePage
from pdf_reme.presentation.pages.recent_page import RecentPage
from pdf_reme.presentation.pages.security_page import SecurityPage
from pdf_reme.presentation.pages.settings_page import SettingsPage
from pdf_reme.presentation.pages.split_page import SplitPage
from pdf_reme.presentation.pages.trash_page import TrashPage
from pdf_reme.presentation.pages.viewer_page import ViewerPage
from pdf_reme.presentation.stylesheet import load_stylesheet, scaled_text
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.update_flow import UpdateFlow
from pdf_reme.presentation.widgets.focus_ring import FocusRing
from pdf_reme.presentation.widgets.language_transition import (
    LanguageTransitionOverlay,
)
from pdf_reme.presentation.widgets.sidebar import SIDEBAR_WIDTH, Sidebar
from pdf_reme.presentation.widgets.task_runner import is_call_in_progress
from pdf_reme.presentation.widgets.theme_transition import (
    ThemeTransitionOverlay,
)
from pdf_reme.shared.app_identity import IDENTITY

_FIRST_SIZE = QSize(1360, 860)
_MINIMUM_SIZE = QSize(1100, 700)
# Çok büyük yazıyla da hiçbir sayfa bundan dar bir pencereye sığmaz.
_SMALLEST_SIZE = QSize(944, 500)
# Başlık çubuğu ve kenarlar.
_WINDOW_FRAME = QSize(16, 40)
# Menü açıkken sayfalara kalması gereken en az genişlik.
_PAGE_WIDTH = 540

# Sayfalar ilk açıldıklarında kurulur (bkz. MainWindow._page).
PAGE_CLASSES: dict[str, type[QWidget]] = {
    "dashboard": DashboardPage,
    "library": LibraryPage,
    "favorites": FavoritesPage,
    "recent": RecentPage,
    "trash": TrashPage,
    "viewer": ViewerPage,
    "edit": EditPage,
    "convert": ConvertPage,
    "pdf_to_images": PdfToImagesPage,
    "merge": MergePage,
    "split": SplitPage,
    "compress": CompressPage,
    "enhance": EnhancePage,
    "bates": BatesPage,
    "security": SecurityPage,
    "settings": SettingsPage,
}

# refresh() metoduna sahip, her show_page() çağrısında
# kendini güncel backend verisiyle tazeleyen sayfalar.
REFRESHABLE_PAGE_KEYS = (
    "dashboard",
    "library",
    "favorites",
    "recent",
    "trash",
    "settings",
)


class MainWindow(QMainWindow):
    def __init__(
        self,
    ) -> None:
        super().__init__()

        self.setWindowTitle(IDENTITY.name)

        # Küçük veya yüksek ölçekli ekranda pencere ekrandan taşmaz.
        room = (
            self.screen().availableSize() - _WINDOW_FRAME
        ).expandedTo(_SMALLEST_SIZE)
        self.setMinimumSize(_MINIMUM_SIZE.boundedTo(room))
        self.resize(_FIRST_SIZE.boundedTo(room))

        self._language_manager = get_language_manager()

        self._theme_manager = get_theme_manager()

        self._pages: dict[
            str,
            QWidget,
        ] = {}

        self._theme_overlay: ThemeTransitionOverlay | None = None
        self._language_overlay: LanguageTransitionOverlay | None = None
        self._shown_language = self._language_manager.current_language
        self._startup_tasks_scheduled = False
        self._may_close = False

        self._setup_ui()
        self._update_flow = UpdateFlow(self)
        self._connect_signals()

        self._focus_ring = FocusRing(QApplication.instance(), self)

        self.show_page(
            "dashboard"
        )

    def _setup_ui(
        self,
    ) -> None:
        root = QWidget()

        root.setObjectName(
            "appRoot"
        )

        # Alt öğelerden önce: stil sayfası sonradan yeniden uygulanmasın.
        root.setProperty("theme", self._theme_manager.current_theme)

        self._root = root

        root_layout = QHBoxLayout(
            root
        )

        root_layout.setContentsMargins(
            0,
            0,
            0,
            0,
        )

        root_layout.setSpacing(
            0
        )

        # =====================================================
        # SIDEBAR
        # =====================================================

        self.sidebar = Sidebar()

        # =====================================================
        # CONTENT
        # =====================================================

        self.content_container = QFrame()

        self.content_container.setObjectName(
            "contentArea"
        )

        self.content_container.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        content_layout = QVBoxLayout(
            self.content_container
        )

        content_layout.setContentsMargins(
            0,
            0,
            0,
            0,
        )

        content_layout.setSpacing(
            0
        )

        self.page_stack = QStackedWidget()

        self.page_stack.setObjectName(
            "pageStack"
        )

        content_layout.addWidget(
            self.page_stack,
            1,
        )

        root_layout.addWidget(
            self.sidebar
        )

        root_layout.addWidget(
            self.content_container,
            1,
        )

        self.setCentralWidget(
            root
        )

        # Tema geçişinde güneş/ay animasyonunu oynatan örtü.
        self._theme_overlay = ThemeTransitionOverlay(root)

        # Dil değişiminde bulanıklaşıp bayrak çeviren örtü.
        self._language_overlay = LanguageTransitionOverlay(root)

    def _page(self, key: str) -> QWidget:
        """Sayfayı döndürür; ilk istekte kurar."""
        page = self._pages.get(key)

        if page is None:
            page = PAGE_CLASSES[key]()
            page.apply_theme()
            self._connect_page(page)
            self._pages[key] = page
            self.page_stack.addWidget(page)

        return page

    def _connect_page(self, page: QWidget) -> None:
        if isinstance(page, ViewerPage):
            page.open_library_requested.connect(
                lambda: self.show_page("library")
            )
        elif isinstance(page, EditPage):
            page.compact_menu_changed.connect(self._fit_sidebar)
        elif isinstance(page, SettingsPage):
            page.defaults_changed.connect(self._apply_tool_defaults)
            page.update_requested.connect(self._update_flow.show_update)
            page.text_size_changed.connect(self._apply_text_size)

        # Ortak gezinme sinyalleri: yalnızca gerek duyan sayfalar tanımlar.
        if hasattr(page, "page_requested"):
            page.page_requested.connect(self.show_page)

        if hasattr(page, "document_open_requested"):
            page.document_open_requested.connect(self._open_document)

        if hasattr(page, "files_requested"):
            page.files_requested.connect(self._open_files)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_sidebar()

    def closeEvent(self, event) -> None:
        if self.has_unsaved_changes() and not self._may_close:
            # Kaydedildikten veya vazgeçildikten sonra yeniden kapatılır.
            event.ignore()
            # Kaydetme kutusu düzenleme ekranındadır.
            self.show_page("edit")
            self._pages["edit"].leave_document(
                lambda: QTimer.singleShot(0, self._close_now)
            )
            return

        # Arka plan işi sürerken pencere kapanırsa iş parçacığı yarıda kalmasın;
        # düzenleme çalışma klasörü de temizlensin. Bu sırada donmuş bir pencere
        # görünmesin.
        self.hide()
        self._update_flow.shutdown()

        for page in self._pages.values():
            if hasattr(page, "shutdown"):
                page.shutdown()

        super().closeEvent(event)

    def _close_now(self) -> None:
        self._may_close = True
        self.close()

    def _apply_tool_defaults(self) -> None:
        """Ayarlar'daki varsayılanlar değişince ilgili araç sayfalarını günceller."""
        for key in ("compress", "split"):
            # Henüz açılmamış sayfa varsayılanları kurulurken okur.
            if key in self._pages:
                self._pages[key].apply_defaults()

    def has_running_work(self) -> bool:
        return is_call_in_progress() or any(
            page.has_running_work()
            for page in self._pages.values()
            if hasattr(page, "has_running_work")
        )

    def has_unsaved_changes(self) -> bool:
        page = self._pages.get("edit")

        return page is not None and page.has_unsaved_changes()

    def showEvent(self, event) -> None:
        super().showEvent(event)

        # Güncelleme denetimi ilk gösterimden sonra bir kez.
        if not self._startup_tasks_scheduled:
            self._startup_tasks_scheduled = True

            QTimer.singleShot(
                1500,
                self._update_flow.run_startup,
            )

    def _connect_signals(
        self,
    ) -> None:

        self.sidebar.page_requested.connect(
            self.show_page
        )

        self._language_manager.language_changed.connect(
            self._on_language_changed
        )

        self._theme_manager.theme_changed.connect(
            self._animate_theme_change
        )

    def show_page(
        self,
        page_key: str,
    ) -> None:

        page = self._page(page_key)

        self.page_stack.setCurrentWidget(
            page
        )

        self.sidebar.set_active_page(
            page_key
        )
        self._fit_sidebar()

        if page_key in REFRESHABLE_PAGE_KEYS:
            page.refresh()

    def _fit_sidebar(self) -> None:
        """Düzenlenen belgeye ve dar pencereye yer açmak için menü daralır."""
        page = self.page_stack.currentWidget()
        self.sidebar.set_compact(
            self.width() < scaled_text(SIDEBAR_WIDTH + _PAGE_WIDTH)
            or (isinstance(page, EditPage) and page.wants_compact_menu)
        )

    def _open_document(
        self,
        document_id: str,
    ) -> None:
        document = backend_gateway.mark_as_opened(document_id)

        if document.document_type == "pdf":
            self._page("viewer").load_document(
                document.stored_path,
                document.display_name,
            )

            self.show_page("viewer")
        else:
            QDesktopServices.openUrl(
                QUrl.fromLocalFile(document.stored_path)
            )

    def _open_files(self, page_key: str, paths: list[str]) -> None:
        self.show_page(page_key)
        self._pages[page_key].add_files(paths)

    def _on_language_changed(
        self,
        language: str,
    ) -> None:
        previous = self._shown_language
        self._shown_language = language

        overlay = self._language_overlay

        if overlay.is_running:
            overlay.stop()

        # Geçiş sırasında tema örtüsü açıksa onu bitir.
        if self._theme_overlay.is_running:
            self._theme_overlay.stop()

        # Pencere görünmüyorsa ya da animasyon Ayarlar'dan kapatıldıysa
        # animasyonsuz uygula.
        if not self.isVisible() or not app_settings.language_animation():
            self._apply_language()
            return

        old_frame = self._root.grab()

        overlay.hide()

        self._apply_language()

        QApplication.sendPostedEvents()

        new_frame = self._root.grab()

        overlay.start(
            old_frame,
            new_frame,
            old_language=previous,
            new_language=language,
        )

    def _apply_language(
        self,
    ) -> None:
        self.sidebar.retranslate_ui()

        for page in self._pages.values():
            page.retranslate_ui()

    def _animate_theme_change(
        self,
        theme: str,
    ) -> None:
        overlay = self._theme_overlay

        if overlay.is_running:
            overlay.stop()

        if self._language_overlay.is_running:
            self._language_overlay.stop()

        # Pencere görünmüyorsa (ör. başlangıç) ya da animasyon Ayarlar'dan
        # kapatıldıysa animasyonsuz uygula.
        if not self.isVisible() or not app_settings.theme_animation():
            self._apply_theme(theme)
            return

        # Eski görüntüyü al, temayı (ağır QSS yenilemesi) ekran
        # donmadan uygula, yeni görüntüyü al; animasyon sadece bu iki
        # resmi karıştırır.
        old_frame = self._root.grab()

        overlay.setGeometry(self._root.rect())
        overlay.hide()

        self._apply_theme(theme)

        QApplication.sendPostedEvents()

        new_frame = self._root.grab()

        theme_button = self.sidebar.theme_button

        overlay.start(
            old_frame,
            new_frame,
            to_dark=theme == "dark",
            target=QPointF(
                theme_button.mapTo(
                    self._root,
                    theme_button.rect().center(),
                )
            ),
        )

    def _apply_theme(
        self,
        theme: str,
    ) -> None:
        app = QApplication.instance()

        if app is not None:
            self._theme_manager.apply_palette(
                app
            )

        self._root.setProperty(
            "theme",
            theme,
        )

        if app is not None:
            # Dinamik property değişikliğinin tüm alt widget
            # ağacında yeniden değerlendirilmesini (repolish)
            # tetiklemenin en güvenilir yolu: aynı stylesheet'i
            # yeniden uygulamak.
            app.setStyleSheet(
                app.styleSheet()
            )

        self._refresh_theme()

    def _apply_text_size(self) -> None:
        load_stylesheet(QApplication.instance())
        self._refresh_theme()
        self._fit_sidebar()

    def _refresh_theme(self) -> None:
        self.sidebar.apply_theme()

        for page in self._pages.values():
            page.apply_theme()
