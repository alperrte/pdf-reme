from collections.abc import Callable
from pathlib import Path

import qtawesome as qta
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.infrastructure.filesystem.file_validation import (
    SUPPORTED_EXTENSIONS,
)
from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.document_format import format_document_meta
from pdf_reme.presentation.document_icons import document_icon
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.stylesheet import scaled_text
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.thumbnails import show_image_thumbnail
from pdf_reme.presentation.widgets.app_dialog import AppDialog
from pdf_reme.presentation.widgets.document_card import OPEN_KEYS
from pdf_reme.presentation.widgets.elided_label import ElidedLabel
from pdf_reme.presentation.widgets.file_drop_area import local_file_paths

_MARGIN_X = 42
_RECENT_LIMIT = 5
_RECENT_ICON_SIZE = 40
_RECENT_THUMBNAIL_RADIUS = 8
_CARD_ICON_BOX = 48
_CARD_ICON = 24
_DROP_ICON = 48
_CHOICE_COLUMNS = 3
# Kart metni bundan dar bir satırda üç sütuna rahat sığmaz.
_THREE_COLUMN_WIDTH = 880

# Sayfa anahtarı ve simgesi; altı kart iki ve üç sütunda da boşluk bırakmaz.
_CARDS = (
    ("edit", "fa5s.edit"),
    ("convert", "fa5s.file-import"),
    ("merge", "fa5s.object-group"),
    ("compress", "fa5s.compress-arrows-alt"),
    ("split", "fa5s.cut"),
    ("security", "fa5s.lock"),
)
_SINGLE_FILE_CHOICES = (
    ("viewer", "fa5s.eye"),
    ("edit", "fa5s.edit"),
    ("compress", "fa5s.compress-arrows-alt"),
    ("merge", "fa5s.object-group"),
    ("split", "fa5s.cut"),
    ("security", "fa5s.lock"),
)
_SEVERAL_FILES_CHOICES = (
    ("merge", "fa5s.object-group"),
    ("pdf_to_images", "fa5s.images"),
)


class DashboardActionCard(QFrame):
    clicked = Signal(str)

    def __init__(
        self,
        *,
        key: str,
        title_key: str,
        description_key: str,
        icon_name: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)

        self._key = key
        self._title_key = title_key
        self._description_key = description_key
        self._icon_name = icon_name

        self._language_manager = get_language_manager()
        self._theme_manager = get_theme_manager()

        self.setObjectName("dashboardActionCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

        self._icon_label = QLabel()
        self._icon_label.setObjectName("dashboardActionIcon")
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_label.setFixedSize(_CARD_ICON_BOX, _CARD_ICON_BOX)

        self._title_label = QLabel()
        self._title_label.setObjectName("dashboardActionTitle")
        self._title_label.setWordWrap(True)

        self._description_label = QLabel()
        self._description_label.setObjectName("dashboardActionDescription")
        self._description_label.setWordWrap(True)

        texts = QVBoxLayout()
        texts.setSpacing(4)
        texts.addWidget(self._title_label)
        texts.addWidget(self._description_label)
        texts.addStretch(1)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)
        layout.addWidget(self._icon_label, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(texts, 1)

        self.retranslate_ui()
        self.apply_theme()

    def retranslate_ui(self) -> None:
        tr = self._language_manager.tr

        self._title_label.setText(tr(self._title_key))
        self._description_label.setText(tr(self._description_key))
        self.setAccessibleName(self._title_label.text())
        self.setAccessibleDescription(self._description_label.text())

    def apply_theme(self) -> None:
        self._icon_label.setPixmap(
            qta.icon(
                self._icon_name, color=self._theme_manager.accent_hex("blue")
            ).pixmap(_CARD_ICON, _CARD_ICON)
        )

    def keyPressEvent(self, event) -> None:
        if event.key() in OPEN_KEYS:
            self.clicked.emit(self._key)
            return

        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if _is_click_inside(self, event):
            self.clicked.emit(self._key)

        super().mouseReleaseEvent(event)


class RecentDocumentRow(QFrame):
    """Son kullanılan belge; satırın tamamı belgeyi açar."""

    open_requested = Signal()

    def __init__(
        self,
        *,
        file_name: str,
        meta_text: str,
        document_type: str = "pdf",
        image_path: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)

        self.setObjectName("recentDocumentRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(file_name)
        self.setAccessibleDescription(meta_text)

        icon_label = QLabel()
        icon_label.setFixedWidth(_RECENT_ICON_SIZE)

        if image_path is None or not show_image_thumbnail(
            icon_label, image_path, _RECENT_ICON_SIZE, _RECENT_THUMBNAIL_RADIUS
        ):
            icon_label.setPixmap(
                document_icon(document_type).pixmap(
                    _RECENT_ICON_SIZE, _RECENT_ICON_SIZE
                )
            )

        name_label = ElidedLabel(file_name)
        name_label.setObjectName("recentDocumentName")

        meta_label = QLabel(meta_text)
        meta_label.setObjectName("recentDocumentMeta")

        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(name_label)
        texts.addWidget(meta_label)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(14)
        layout.addWidget(icon_label)
        layout.addLayout(texts, 1)

    def keyPressEvent(self, event) -> None:
        if event.key() in OPEN_KEYS:
            self.open_requested.emit()
            return

        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if _is_click_inside(self, event):
            self.open_requested.emit()

        super().mouseReleaseEvent(event)


class _FileDropArea(QFrame):
    """Dosya bekler; PDF gelince onunla ne yapılacağını sorar."""

    pick_requested = Signal()
    choice_made = Signal(str, list)

    def __init__(self) -> None:
        super().__init__()

        self._paths: list[str] = []
        self._choice_buttons: dict[str, QPushButton] = {}

        self._language_manager = get_language_manager()
        self._theme_manager = get_theme_manager()

        self.setObjectName("dashboardDropArea")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(20)

        self._icon_label = QLabel()

        self._title_label = ElidedLabel()
        self._title_label.setObjectName("dashboardDropTitle")

        self._hint_label = QLabel()
        self._hint_label.setObjectName("dashboardDropHint")
        self._hint_label.setWordWrap(True)

        texts = QVBoxLayout()
        texts.setSpacing(4)
        texts.addWidget(self._title_label)
        texts.addWidget(self._hint_label)

        self._pick_button = self._button("opPrimaryButton")
        self._pick_button.clicked.connect(self.pick_requested)

        self._cancel_button = self._button("opSecondaryButton")
        self._cancel_button.clicked.connect(self._on_cancel)

        header = QHBoxLayout()
        header.setSpacing(20)
        header.addWidget(self._icon_label)
        header.addLayout(texts, 1)
        header.addWidget(self._pick_button)
        header.addWidget(self._cancel_button)

        self._choices = QWidget()
        self._choices_layout = QGridLayout(self._choices)
        self._choices_layout.setContentsMargins(0, 0, 0, 0)
        self._choices_layout.setSpacing(12)

        for column in range(_CHOICE_COLUMNS):
            self._choices_layout.setColumnStretch(column, 1)

        layout.addLayout(header)
        layout.addWidget(self._choices)

        self._refresh()

    @staticmethod
    def _button(object_name: str) -> QPushButton:
        button = QPushButton()
        button.setObjectName(object_name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setMinimumHeight(44)

        return button

    def set_dragging(self, dragging: bool) -> None:
        self.setProperty("dragging", dragging)
        self.style().unpolish(self)
        self.style().polish(self)

    def show_choices(self, paths: list[str]) -> None:
        self._paths = list(paths)
        self._refresh()
        next(iter(self._choice_buttons.values())).setFocus()

    def reset(self) -> None:
        self._paths.clear()
        self._refresh()

    def _on_cancel(self) -> None:
        self.reset()
        self._pick_button.setFocus()

    def _refresh(self) -> None:
        self._rebuild_choices()

        waiting = not self._paths
        self._pick_button.setVisible(waiting)
        self._cancel_button.setVisible(not waiting)
        self._choices.setVisible(not waiting)

        self.retranslate_ui()
        self.apply_theme()

    def _rebuild_choices(self) -> None:
        for button in self._choice_buttons.values():
            self._choices_layout.removeWidget(button)
            button.hide()
            button.deleteLater()

        self._choice_buttons.clear()

        for index, (key, _icon) in enumerate(self._current_choices()):
            button = self._button("opSecondaryButton")
            button.clicked.connect(self._choose(key))
            self._choices_layout.addWidget(
                button, *divmod(index, _CHOICE_COLUMNS)
            )
            self._choice_buttons[key] = button

    def _current_choices(self) -> tuple[tuple[str, str], ...]:
        if not self._paths:
            return ()

        return (
            _SINGLE_FILE_CHOICES
            if len(self._paths) == 1
            else _SEVERAL_FILES_CHOICES
        )

    def _choose(self, key: str) -> Callable[[], None]:
        def choose() -> None:
            paths = list(self._paths)
            self.reset()
            self.choice_made.emit(key, paths)

        return choose

    def retranslate_ui(self) -> None:
        tr = self._language_manager.tr
        count = len(self._paths)

        if count == 0:
            self._title_label.setText(tr("dashboard.drop.title"))
            self._hint_label.setText(tr("dashboard.drop.hint"))
        else:
            self._title_label.setText(
                Path(self._paths[0]).name
                if count == 1
                else tr("dashboard.drop.count").format(count=count)
            )
            self._hint_label.setText(
                tr(
                    "dashboard.drop.question"
                    if count == 1
                    else "dashboard.drop.question_multi"
                )
            )

        self._pick_button.setText(tr("tool.pick_file"))
        self._cancel_button.setText(tr("dialog.cancel"))

        for key, button in self._choice_buttons.items():
            button.setText(tr(f"dashboard.action.{key}"))

    def apply_theme(self) -> None:
        icon = (
            document_icon("pdf")
            if self._paths
            else qta.icon(
                "fa5s.cloud-upload-alt",
                color=self._theme_manager.accent_hex("blue"),
            )
        )
        self._icon_label.setPixmap(icon.pixmap(_DROP_ICON, _DROP_ICON))
        self._pick_button.setIcon(
            self._theme_manager.primary_icon("fa5s.folder-open")
        )

        for key, icon_name in self._current_choices():
            self._choice_buttons[key].setIcon(
                self._theme_manager.control_icon(icon_name, "blue")
            )


class DashboardPage(QWidget):
    page_requested = Signal(str)
    document_open_requested = Signal(str)
    # Sayfa anahtarı ve o sayfaya verilecek dosya yolları.
    files_requested = Signal(str, list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._language_manager = get_language_manager()

        self._cards: list[DashboardActionCard] = []
        self._card_columns = 0
        self._recent_rows: list[RecentDocumentRow] = []

        self.setObjectName("dashboardPage")
        self.setAcceptDrops(True)

        self._setup_ui()
        self.retranslate_ui()

    def _setup_ui(self) -> None:
        self._title_label = QLabel()
        self._title_label.setObjectName("dashboardTitle")

        self._subtitle_label = QLabel()
        self._subtitle_label.setObjectName("dashboardSubtitle")

        header = QVBoxLayout()
        header.setSpacing(2)
        header.addWidget(self._title_label)
        header.addWidget(self._subtitle_label)

        self._drop_area = _FileDropArea()
        self._drop_area.pick_requested.connect(self._on_pick)
        self._drop_area.choice_made.connect(self.files_requested)

        self._cards_layout = QGridLayout()
        self._cards_layout.setSpacing(16)

        for key, icon_name in _CARDS:
            card = DashboardActionCard(
                key=key,
                title_key=f"sidebar.nav.{key}",
                description_key=f"dashboard.card.{key}.description",
                icon_name=icon_name,
            )
            card.clicked.connect(self.page_requested)
            self._cards.append(card)

        content = QWidget()
        content.setObjectName("dashboardContent")

        layout = QVBoxLayout(content)
        layout.setContentsMargins(_MARGIN_X, 32, _MARGIN_X, 36)
        layout.setSpacing(28)
        layout.addLayout(header)
        layout.addWidget(self._drop_area)
        layout.addLayout(self._cards_layout)
        layout.addLayout(self._build_recent_section())
        layout.addStretch(1)

        self._scroll_area = QScrollArea()
        self._scroll_area.setObjectName("dashboardScrollArea")
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll_area.setWidget(content)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.addWidget(self._scroll_area)

        self._arrange_cards()

    def _build_recent_section(self) -> QVBoxLayout:
        self._recent_title_label = QLabel()
        self._recent_title_label.setObjectName("dashboardSectionTitle")

        self._show_all_button = QPushButton()
        self._show_all_button.setObjectName("dashboardTextButton")
        self._show_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._show_all_button.clicked.connect(
            lambda: self.page_requested.emit("recent")
        )

        header = QHBoxLayout()
        header.addWidget(self._recent_title_label)
        header.addStretch(1)
        header.addWidget(self._show_all_button)

        self._empty_recent_label = QLabel()
        self._empty_recent_label.setObjectName("dashboardEmptyText")
        self._empty_recent_label.setWordWrap(True)

        self._recent_layout = QVBoxLayout()
        self._recent_layout.setSpacing(10)
        self._recent_layout.addLayout(header)
        self._recent_layout.addWidget(self._empty_recent_label)

        return self._recent_layout

    def _arrange_cards(self) -> None:
        """Kart sütunlarını pencere genişliğine ve yazı boyutuna uydurur."""
        available = self.width() - 2 * _MARGIN_X
        columns = 3 if available >= scaled_text(_THREE_COLUMN_WIDTH) else 2

        if columns == self._card_columns:
            return

        self._card_columns = columns

        for index, card in enumerate(self._cards):
            self._cards_layout.addWidget(card, *divmod(index, columns))

        for column in range(3):
            self._cards_layout.setColumnStretch(column, int(column < columns))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange_cards()

    def retranslate_ui(self) -> None:
        tr = self._language_manager.tr

        self._title_label.setText(tr("dashboard.title"))
        self._scroll_area.setAccessibleName(self._title_label.text())
        self._subtitle_label.setText(tr("dashboard.subtitle"))
        self._recent_title_label.setText(tr("dashboard.panel.recent.title"))
        self._show_all_button.setText(tr("dashboard.panel.recent.show_all"))
        self._empty_recent_label.setText(tr("dashboard.panel.recent.empty"))

        self._drop_area.retranslate_ui()

        for card in self._cards:
            card.retranslate_ui()

    def apply_theme(self) -> None:
        self._arrange_cards()
        self._drop_area.apply_theme()

        for card in self._cards:
            card.apply_theme()

    def refresh(self) -> None:
        self._drop_area.reset()

        for row in self._recent_rows:
            row.setParent(None)
            row.deleteLater()

        self._recent_rows.clear()

        documents = backend_gateway.fetch_recent(limit=_RECENT_LIMIT)

        self._empty_recent_label.setVisible(not documents)
        self._show_all_button.setVisible(bool(documents))

        for document in documents:
            row = RecentDocumentRow(
                file_name=document.display_name,
                meta_text=format_document_meta(
                    document, date=document.last_opened_at
                ),
                document_type=document.document_type,
                image_path=(
                    document.stored_path
                    if document.document_type == "image"
                    else None
                ),
            )
            row.open_requested.connect(
                lambda document_id=document.id: (
                    self.document_open_requested.emit(document_id)
                )
            )
            self._recent_layout.addWidget(row)
            self._recent_rows.append(row)

    # ------------------------------------------------------------------
    # Dosya bırakma ve seçme
    # ------------------------------------------------------------------

    def _on_pick(self) -> None:
        extensions = " ".join(f"*{item}" for item in SUPPORTED_EXTENSIONS)
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            self._language_manager.tr("dashboard.drop.dialog_title"),
            "",
            f"{extensions} ({extensions})",
        )

        if paths:
            self._offer_files(paths)

    def _offer_files(self, paths: list[str]) -> None:
        """PDF'te işlemi sorar; görsel ve Office dosyası yalnız dönüştürülür."""
        types = {
            SUPPORTED_EXTENSIONS.get(Path(path).suffix.lower())
            for path in paths
        }

        if types == {"pdf"}:
            self._drop_area.show_choices(paths)
        elif types.isdisjoint({"pdf", None}):
            self.files_requested.emit("convert", paths)
        else:
            tr = self._language_manager.tr
            reason = "unsupported" if None in types else "mixed"

            AppDialog.inform(
                self,
                title=tr(f"dashboard.drop.{reason}_title"),
                body=tr(f"dashboard.drop.{reason}_body"),
            )

    def dragEnterEvent(self, event) -> None:
        if local_file_paths(event.mimeData()):
            event.acceptProposedAction()
            self._drop_area.set_dragging(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._drop_area.set_dragging(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._drop_area.set_dragging(False)
        event.acceptProposedAction()
        self._offer_files(local_file_paths(event.mimeData()))


def _is_click_inside(widget: QWidget, event) -> bool:
    return (
        event.button() == Qt.MouseButton.LeftButton
        and widget.rect().contains(event.position().toPoint())
    )
