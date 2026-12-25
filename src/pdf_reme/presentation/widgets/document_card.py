import qtawesome as qta
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.presentation.document_format import type_icon
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.thumbnails import show_image_thumbnail
from pdf_reme.presentation.widgets.elided_label import ElidedLabel
from pdf_reme.presentation.widgets.icon_button import describe_button
from pdf_reme.presentation.widgets.selection_check import SelectionCheck

CARD_SHADOW_BLUR_REST = 20
CARD_SHADOW_BLUR_HOVER = 34
CARD_SHADOW_Y_REST = 4
CARD_SHADOW_Y_HOVER = 10

_FAVORITE_COLOR = "#F5A623"

_ICON_BOX_SIZE = 48
_THUMBNAIL_BOX_SIZE = 64
_ICON_BOX_RADIUS = 12

_MARGIN_X = 16
_MARGIN_Y = 14

_OPEN_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)


def _box_size(document: Document) -> int:
    return (
        _THUMBNAIL_BOX_SIZE
        if document.document_type == "image"
        else _ICON_BOX_SIZE
    )


class DocumentCard(QFrame):
    """Kütüphane listelerinin tek satırlık belge kartı.

    Yüksekliği yalnızca belge türüne bağlıdır (`height_for`); liste, görünmeyen
    kartları oluşturmadan yerlerini hesaplayabilir.
    """

    open_requested = Signal(str)
    selection_toggled = Signal(str, bool)
    favorite_toggled = Signal(str)
    trash_requested = Signal(str)
    restore_requested = Signal(str)
    delete_forever_requested = Signal(str)
    reveal_requested = Signal(str)

    def __init__(
        self,
        document: Document,
        meta_text: str,
        variant: str = "library",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)

        self._document_id = document.id
        self._display_name = document.display_name
        self._meta_text = meta_text
        self._is_favorite = document.is_favorite
        self._variant = variant
        self._selection_mode = False
        self._box_size = _box_size(document)

        self._icon_name, self._icon_accent = type_icon(
            document.document_type
        )

        self._image_path = (
            document.stored_path
            if document.document_type == "image"
            else None
        )

        self._language_manager = get_language_manager()
        self._theme_manager = get_theme_manager()

        self.setObjectName("documentCard")
        self.setFixedHeight(self.height_for(document))

        self._setup_ui()
        self.retranslate_ui()
        self.apply_theme()

    @staticmethod
    def height_for(document: Document) -> int:
        return _box_size(document) + 2 * _MARGIN_Y

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)

        layout.setContentsMargins(_MARGIN_X, _MARGIN_Y, _MARGIN_X, _MARGIN_Y)
        layout.setSpacing(14)

        self._selection_check = SelectionCheck()

        self._selection_check.setVisible(False)
        self._selection_check.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._selection_check.setAccessibleName(self._display_name)

        self._selection_check.clicked.connect(
            lambda: self._set_selected_from_user(
                self._selection_check.isChecked()
            )
        )

        layout.addWidget(self._selection_check)

        icon_container = QFrame()

        icon_container.setObjectName("dashboardActionIconContainer")

        icon_container.setProperty("accentColor", self._icon_accent)

        icon_container.setFixedSize(self._box_size, self._box_size)

        icon_layout = QVBoxLayout(icon_container)

        icon_layout.setContentsMargins(0, 0, 0, 0)

        self._icon_label = QLabel()

        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon_layout.addWidget(self._icon_label)

        text_container = QWidget()

        text_layout = QVBoxLayout(text_container)

        text_layout.setContentsMargins(0, 0, 0, 0)

        text_layout.setSpacing(3)

        self._title_label = ElidedLabel(self._display_name)

        self._title_label.setObjectName("documentCardTitle")

        self._meta_label = QLabel(self._meta_text)

        self._meta_label.setObjectName("documentCardMeta")

        text_layout.addWidget(self._title_label)

        text_layout.addWidget(self._meta_label)

        button_row = QHBoxLayout()

        button_row.setSpacing(6)

        self._reveal_button = QPushButton()

        self._reveal_button.setObjectName("documentCardIconButton")

        self._reveal_button.setFixedSize(34, 34)

        self._reveal_button.setCursor(Qt.CursorShape.PointingHandCursor)

        self._reveal_button.clicked.connect(
            lambda: self.reveal_requested.emit(self._document_id)
        )

        if self._variant == "trash":
            self._restore_button = QPushButton()

            self._restore_button.setObjectName("recentDocumentOpenButton")

            self._restore_button.setCursor(Qt.CursorShape.PointingHandCursor)

            self._restore_button.clicked.connect(
                lambda: self.restore_requested.emit(self._document_id)
            )

            self._delete_forever_button = QPushButton()

            self._delete_forever_button.setObjectName("documentCardIconButton")

            self._delete_forever_button.setProperty("danger", True)

            self._delete_forever_button.setFixedSize(34, 34)

            self._delete_forever_button.setCursor(Qt.CursorShape.PointingHandCursor)

            self._delete_forever_button.clicked.connect(
                lambda: self.delete_forever_requested.emit(self._document_id)
            )

            button_row.addWidget(self._restore_button)
            button_row.addWidget(self._reveal_button)
            button_row.addWidget(self._delete_forever_button)
        else:
            self._favorite_button = QPushButton()

            self._favorite_button.setObjectName("documentCardIconButton")

            self._favorite_button.setFixedSize(34, 34)

            self._favorite_button.setCursor(Qt.CursorShape.PointingHandCursor)

            self._favorite_button.clicked.connect(
                lambda: self.favorite_toggled.emit(self._document_id)
            )

            self._trash_button = QPushButton()

            self._trash_button.setObjectName("documentCardIconButton")

            self._trash_button.setFixedSize(34, 34)

            self._trash_button.setCursor(Qt.CursorShape.PointingHandCursor)

            self._trash_button.clicked.connect(
                lambda: self.trash_requested.emit(self._document_id)
            )

            button_row.addWidget(self._reveal_button)
            button_row.addWidget(self._favorite_button)
            button_row.addWidget(self._trash_button)

        self._actions_widget = QWidget()

        button_row.setContentsMargins(0, 0, 0, 0)

        self._actions_widget.setLayout(button_row)

        layout.addWidget(icon_container)
        layout.addWidget(text_container, 1)
        layout.addWidget(self._actions_widget)

        self._update_interaction()

    def retranslate_ui(self) -> None:
        self.setAccessibleName(f"{self._display_name}, {self._meta_text}")

        self._describe(
            self._reveal_button,
            self._language_manager.tr("document.action.reveal")
        )

        if self._variant == "trash":
            restore = self._language_manager.tr("document.action.restore")
            self._restore_button.setText(restore)
            self._restore_button.setAccessibleName(
                f"{restore}: {self._display_name}"
            )

            self._describe(
                self._delete_forever_button,
                self._language_manager.tr("document.action.delete_forever")
            )
        else:
            self._describe(
                self._favorite_button,
                self._language_manager.tr(
                    "document.action.unfavorite"
                    if self._is_favorite
                    else "document.action.favorite"
                )
            )

            self._describe(
                self._trash_button,
                self._language_manager.tr("document.action.trash")
            )

    def _describe(self, button: QPushButton, text: str) -> None:
        describe_button(button, text, subject=self._display_name)

    def apply_theme(self) -> None:
        self._selection_check.apply_theme()

        self._reveal_button.setIcon(
            qta.icon(
                "fa5s.folder-open",
                color=self._theme_manager.icon_color(),
            )
        )

        if not self._image_path or not show_image_thumbnail(
            self._icon_label,
            self._image_path,
            _THUMBNAIL_BOX_SIZE,
            _ICON_BOX_RADIUS,
        ):
            self._icon_label.setPixmap(
                qta.icon(
                    self._icon_name,
                    color=self._theme_manager.accent_hex(self._icon_accent),
                ).pixmap(24, 24)
            )

        if self._variant == "trash":
            self._delete_forever_button.setIcon(
                qta.icon("fa5s.trash", color="#E5484D")
            )

            self._restore_button.setIcon(
                qta.icon(
                    "fa5s.undo",
                    color=self._theme_manager.accent_hex("blue"),
                )
            )
        else:
            self._favorite_button.setIcon(
                qta.icon(
                    "fa5s.star" if self._is_favorite else "fa5.star",
                    color=(
                        _FAVORITE_COLOR
                        if self._is_favorite
                        else self._theme_manager.icon_color()
                    ),
                )
            )

            self._trash_button.setIcon(
                qta.icon(
                    "fa5s.trash-alt",
                    color=self._theme_manager.icon_color(),
                )
            )

        self._apply_shadow(hovered=False)

    @property
    def document_id(self) -> str:
        return self._document_id

    @property
    def is_selected(self) -> bool:
        return self._selection_check.isChecked()

    def set_selection_mode(self, enabled: bool) -> None:
        self._selection_mode = enabled

        self._selection_check.setVisible(enabled)
        self._actions_widget.setVisible(not enabled)

        if not enabled:
            self.set_selected(False)

        self._update_interaction()

    def set_selected(self, selected: bool) -> None:
        self._selection_check.setChecked(selected)

        self.setProperty("selected", selected)

        self.style().unpolish(self)
        self.style().polish(self)

    def _set_selected_from_user(self, selected: bool) -> None:
        self.set_selected(selected)

        self.selection_toggled.emit(self._document_id, selected)

    def _opens_on_click(self) -> bool:
        return not self._selection_mode and self._variant != "trash"

    def _update_interaction(self) -> None:
        opens = self._opens_on_click()

        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if opens or self._selection_mode
            else Qt.CursorShape.ArrowCursor
        )
        self.setFocusPolicy(
            Qt.FocusPolicy.TabFocus if opens else Qt.FocusPolicy.NoFocus
        )

    def focus_targets(self) -> list[QWidget]:
        """Klavyeyle gezilen parçalar, soldan sağa."""
        if self._selection_mode:
            return [self._selection_check]

        buttons = (
            (
                self._restore_button,
                self._reveal_button,
                self._delete_forever_button,
            )
            if self._variant == "trash"
            else (
                self._reveal_button,
                self._favorite_button,
                self._trash_button,
            )
        )

        return [*([self] if self._opens_on_click() else []), *buttons]

    def focus_part(self, index: int, reason: Qt.FocusReason) -> None:
        targets = self.focus_targets()
        targets[min(index, len(targets) - 1)].setFocus(reason)

    def keyPressEvent(self, event) -> None:
        if self._opens_on_click() and event.key() in _OPEN_KEYS:
            self.open_requested.emit(self._document_id)
            return

        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            if self._selection_mode:
                self._set_selected_from_user(not self.is_selected)
            elif self._opens_on_click():
                self.open_requested.emit(self._document_id)

        super().mouseReleaseEvent(event)

    def _apply_shadow(self, *, hovered: bool) -> None:
        shadow = QGraphicsDropShadowEffect(self)

        shadow.setBlurRadius(
            CARD_SHADOW_BLUR_HOVER if hovered else CARD_SHADOW_BLUR_REST
        )

        shadow.setXOffset(0)

        shadow.setYOffset(CARD_SHADOW_Y_HOVER if hovered else CARD_SHADOW_Y_REST)

        shadow.setColor(QColor(self._theme_manager.shadow_color()))

        self.setGraphicsEffect(shadow)

    def enterEvent(self, event) -> None:
        self._apply_shadow(hovered=True)

        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._apply_shadow(hovered=False)

        super().leaveEvent(event)
