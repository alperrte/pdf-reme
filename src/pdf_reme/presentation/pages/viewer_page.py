from pathlib import Path

import qtawesome as qta
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.presentation.backend_gateway import OperationError, can_draw
from pdf_reme.presentation.document_icons import document_icon
from pdf_reme.presentation.encrypted_pdf_resolver import EncryptedPdfResolver
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.widgets.app_dialog import AppDialog
from pdf_reme.presentation.widgets.elided_label import ElidedLabel
from pdf_reme.presentation.widgets.icon_button import describe_button

_ZOOM_STEP = 0.15
_ZOOM_MIN = 0.25
_ZOOM_MAX = 4.0


class ViewerPage(QWidget):
    open_library_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)

        self._language_manager = get_language_manager()
        self._theme_manager = get_theme_manager()

        self._document = QPdfDocument(self)
        self._resolver = EncryptedPdfResolver(self)

        self._zoom_factor = 1.0

        self._setup_ui()
        self.retranslate_ui()
        self.apply_theme()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        layout.setContentsMargins(42, 34, 42, 34)
        layout.setSpacing(0)

        self._stack = QStackedLayout()
        # Önce sayfaya bağlanır; yoksa ilk içerik ayrı bir pencere olarak açılır.
        layout.addLayout(self._stack)

        # =====================================================
        # EMPTY STATE
        # =====================================================

        empty_widget = QWidget()

        empty_layout = QVBoxLayout(empty_widget)

        self._empty_icon_label = QLabel()

        self._empty_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._empty_title_label = QLabel()

        self._empty_title_label.setObjectName("pageTitle")
        self._empty_title_label.setWordWrap(True)

        self._empty_title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._empty_description_label = QLabel()

        self._empty_description_label.setObjectName("dashboardEmptyText")

        self._empty_description_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._empty_description_label.setWordWrap(True)

        self._empty_open_library_button = QPushButton()

        self._empty_open_library_button.setObjectName("opPrimaryButton")

        self._empty_open_library_button.setMinimumHeight(44)

        self._empty_open_library_button.setCursor(Qt.CursorShape.PointingHandCursor)

        self._empty_open_library_button.clicked.connect(
            self.open_library_requested
        )

        empty_layout.addStretch()
        empty_layout.addWidget(self._empty_icon_label)
        empty_layout.addSpacing(12)
        empty_layout.addWidget(self._empty_title_label)
        empty_layout.addWidget(self._empty_description_label)
        empty_layout.addSpacing(16)
        empty_layout.addWidget(
            self._empty_open_library_button,
            0,
            Qt.AlignmentFlag.AlignCenter,
        )
        empty_layout.addStretch()

        # =====================================================
        # VIEWER CONTENT
        # =====================================================

        viewer_widget = QWidget()

        viewer_layout = QVBoxLayout(viewer_widget)

        viewer_layout.setContentsMargins(0, 0, 0, 0)

        viewer_layout.setSpacing(12)

        toolbar = QHBoxLayout()

        toolbar.setSpacing(10)

        self._file_name_label = ElidedLabel()

        self._file_name_label.setObjectName("pageTitle")

        self._page_indicator_label = QLabel()

        self._page_indicator_label.setObjectName("documentCardMeta")

        self._zoom_out_button = QPushButton()

        self._zoom_out_button.setObjectName("documentCardIconButton")

        self._zoom_out_button.setFixedSize(34, 34)

        self._zoom_out_button.setCursor(Qt.CursorShape.PointingHandCursor)

        self._zoom_out_button.clicked.connect(self._zoom_out)

        self._zoom_in_button = QPushButton()

        self._zoom_in_button.setObjectName("documentCardIconButton")

        self._zoom_in_button.setFixedSize(34, 34)

        self._zoom_in_button.setCursor(Qt.CursorShape.PointingHandCursor)

        self._zoom_in_button.clicked.connect(self._zoom_in)

        toolbar.addWidget(self._file_name_label, 1)
        toolbar.addWidget(self._page_indicator_label)
        toolbar.addWidget(self._zoom_out_button)
        toolbar.addWidget(self._zoom_in_button)

        self._pdf_view = QPdfView()

        self._pdf_view.setObjectName("viewerPdfView")

        self._pdf_view.setDocument(self._document)

        self._pdf_view.setPageMode(QPdfView.PageMode.MultiPage)

        self._pdf_view.setZoomMode(QPdfView.ZoomMode.Custom)

        self._pdf_view.pageNavigator().currentPageChanged.connect(
            self._update_page_indicator
        )

        viewer_layout.addLayout(toolbar)
        viewer_layout.addWidget(self._pdf_view, 1)

        self._stack.addWidget(empty_widget)
        self._stack.addWidget(viewer_widget)

    def retranslate_ui(self) -> None:
        self._empty_title_label.setText(
            self._language_manager.tr("viewer.empty_title")
        )

        self._empty_description_label.setText(
            self._language_manager.tr("viewer.empty_description")
        )

        self._empty_open_library_button.setText(
            self._language_manager.tr("viewer.open_library_button")
        )
        describe_button(
            self._zoom_out_button, self._language_manager.tr("preview.zoom_out")
        )
        describe_button(
            self._zoom_in_button, self._language_manager.tr("preview.zoom_in")
        )
        self._pdf_view.setAccessibleName(
            self._language_manager.tr("viewer.page_view")
        )

    def apply_theme(self) -> None:
        self._empty_icon_label.setPixmap(
            document_icon("pdf").pixmap(72, 72)
        )

        self._zoom_out_button.setIcon(
            qta.icon(
                "fa5s.search-minus",
                color=self._theme_manager.icon_color(),
            )
        )

        self._zoom_in_button.setIcon(
            qta.icon(
                "fa5s.search-plus",
                color=self._theme_manager.icon_color(),
            )
        )

        # Sayfanın çevresini QPdfView paletin "Dark" rengiyle boyar.
        palette = self._pdf_view.palette()
        palette.setColor(
            QPalette.ColorRole.Dark,
            QColor(str(self._theme_manager.tokens()["border"])),
        )
        self._pdf_view.setPalette(palette)

    def load_document(
        self,
        stored_path: str,
        display_name: str,
    ) -> None:
        self._resolver.clear()

        try:
            resolved = self._resolver.resolve(stored_path)
        except OperationError:
            resolved = None

        if resolved is None:
            self._stack.setCurrentIndex(0)

            return

        if (
            not can_draw(Path(resolved))
            or self._document.load(resolved) != QPdfDocument.Error.None_
        ):
            AppDialog.inform(
                self,
                title=self._language_manager.tr("viewer.load_error_title"),
                body=self._language_manager.tr("viewer.load_error_body"),
                variant="danger",
                icon_name="fa5s.exclamation",
            )

            self._stack.setCurrentIndex(0)

            return

        self._file_name_label.setText(display_name)

        self._zoom_factor = 1.0

        self._pdf_view.setZoomFactor(self._zoom_factor)

        self._stack.setCurrentIndex(1)

        self._update_page_indicator()

    def add_files(self, paths: list[str]) -> None:
        """Ana sayfadan gönderilen PDF'i kütüphaneye eklemeden açar."""
        self.load_document(paths[0], Path(paths[0]).name)

    def _update_page_indicator(self, *_args) -> None:
        page_count = self._document.pageCount()

        navigator = self._pdf_view.pageNavigator()

        current_index = navigator.currentPage() if navigator is not None else 0

        self._page_indicator_label.setText(
            f"{current_index + 1} / {max(page_count, 1)}"
        )

    def _zoom_in(self) -> None:
        self._zoom_factor = min(_ZOOM_MAX, self._zoom_factor + _ZOOM_STEP)

        self._pdf_view.setZoomFactor(self._zoom_factor)

    def _zoom_out(self) -> None:
        self._zoom_factor = max(_ZOOM_MIN, self._zoom_factor - _ZOOM_STEP)

        self._pdf_view.setZoomFactor(self._zoom_factor)
