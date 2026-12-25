"""Önizleme ve ayarlar: geniş ekranda yan yana, dar ekranda alt alta."""

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import QBoxLayout, QScrollArea, QVBoxLayout, QWidget

from pdf_reme.presentation.components.preview_panel import PreviewPanel

_SETTINGS_WIDTH = 340
_PREVIEW_MIN_WIDTH = 400
_COLUMN_GAP = 12
# Bundan dar sayfada ayarlar önizlemenin altına iner.
_STACK_BELOW_WIDTH = _PREVIEW_MIN_WIDTH + _COLUMN_GAP + _SETTINGS_WIDTH
_VIEW_MIN_HEIGHT = 170
_STACKED_VIEW_MIN_HEIGHT = 360
# Qt'nin QWIDGETSIZE_MAX değeri: sabit genişliği geri alır.
_UNBOUNDED_WIDTH = 16_777_215


class _SettingsScroll(QScrollArea):
    """Yan sütunda kendi içinde kayar; alta inince içeriği kadar yer ister."""

    def __init__(self, content: QWidget) -> None:
        super().__init__()

        # setWidget olay süzgecini hemen çağırır.
        self._stacked = False
        self.setObjectName("dashboardScrollArea")
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.setWidget(content)

    def set_stacked(self, stacked: bool) -> None:
        self._stacked = stacked

        if stacked:
            self.setMinimumWidth(0)
            self.setMaximumWidth(_UNBOUNDED_WIDTH)
        else:
            self.setFixedWidth(_SETTINGS_WIDTH)

        self.updateGeometry()

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()

        if self._stacked:
            hint.setHeight(
                self.widget().layout().totalHeightForWidth(self.width())
            )

        return hint

    def eventFilter(self, watched, event) -> bool:
        if (
            self._stacked
            and watched is self.widget()
            and event.type() == QEvent.Type.LayoutRequest
        ):
            self.updateGeometry()

        return super().eventFilter(watched, event)


class PreviewSplit(QScrollArea):
    def __init__(
        self,
        preview: PreviewPanel,
        settings: QWidget,
        header: QWidget | None = None,
    ) -> None:
        """`header`, önizlemenin üstünde durur."""
        super().__init__()

        self._preview = preview
        self._settings_scroll = _SettingsScroll(settings)

        body = QWidget()
        body.setObjectName("dashboardContent")

        self._body_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(_COLUMN_GAP)

        preview_column = QVBoxLayout()
        preview_column.setSpacing(_COLUMN_GAP)

        if header is not None:
            preview_column.addWidget(header)

        preview_column.addWidget(preview, 1)

        self._body_layout.addLayout(preview_column, 1)
        self._body_layout.addWidget(self._settings_scroll)

        self.setObjectName("dashboardScrollArea")
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setWidget(body)
        self.fit_to(_STACK_BELOW_WIDTH)

    def fit_to(self, width: int) -> None:
        stacked = width < _STACK_BELOW_WIDTH

        self._body_layout.setDirection(
            QBoxLayout.Direction.TopToBottom
            if stacked
            else QBoxLayout.Direction.LeftToRight
        )
        self._settings_scroll.set_stacked(stacked)
        self._preview.view.setMinimumHeight(
            _STACKED_VIEW_MIN_HEIGHT if stacked else _VIEW_MIN_HEIGHT
        )
