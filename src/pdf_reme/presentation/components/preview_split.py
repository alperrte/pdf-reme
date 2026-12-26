"""Önizleme ve ayarlar: geniş ekranda yan yana, dar ekranda alt alta."""

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import QBoxLayout, QScrollArea, QVBoxLayout, QWidget

from pdf_reme.presentation.stylesheet import scaled_text

_COLUMN_GAP = 12
_VIEW_MIN_HEIGHT = 170
_STACKED_VIEW_MIN_HEIGHT = 360
# Qt'nin QWIDGETSIZE_MAX değeri: sabit genişliği geri alır.
_UNBOUNDED_WIDTH = 16_777_215


class _SettingsScroll(QScrollArea):
    """Yan sütunda kendi içinde kayar; alta inince içeriği kadar yer ister."""

    content_changed = Signal()

    def __init__(self, content: QWidget, width: int) -> None:
        super().__init__()

        # setWidget olay süzgecini hemen çağırır.
        self._stacked = False
        self._column_width = width
        self.setObjectName("dashboardScrollArea")
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.setWidget(content)

    def column_width(self) -> int:
        """Yatay kaydırma kapalı olduğundan sütun içerikten dar olamaz."""
        content = (
            self.widget().minimumSizeHint().width()
            + self.verticalScrollBar().sizeHint().width()
        )

        return max(scaled_text(self._column_width), content)

    def set_stacked(self, stacked: bool) -> None:
        self._stacked = stacked

        if stacked:
            self.setMinimumWidth(0)
            self.setMaximumWidth(_UNBOUNDED_WIDTH)
        else:
            self.setFixedWidth(self.column_width())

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
            watched is self.widget()
            and event.type() == QEvent.Type.LayoutRequest
        ):
            self.content_changed.emit()

        return super().eventFilter(watched, event)


class PreviewSplit(QScrollArea):
    def __init__(
        self,
        preview: QWidget,
        view: QWidget,
        settings: QWidget,
        header: QWidget | None = None,
        *,
        preview_min_width: int = 400,
        settings_width: int = 360,
    ) -> None:
        """`view`, önizlemenin büyüyen alanıdır; `header` üstünde durur."""
        super().__init__()

        self._view = view
        self._preview_min_width = preview_min_width
        self._settings_scroll = _SettingsScroll(settings, settings_width)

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
        self._settings_scroll.content_changed.connect(self._arrange)
        self._arrange()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)

        # Yazı boyutu değişince sütun genişliği de değişir.
        if event.type() == QEvent.Type.StyleChange:
            self._arrange()

    def _arrange(self) -> None:
        """Yan yana sığmayan ayarları önizlemenin altına indirir."""
        stacked = self.width() < (
            self._preview_min_width
            + _COLUMN_GAP
            + self._settings_scroll.column_width()
        )

        self._body_layout.setDirection(
            QBoxLayout.Direction.TopToBottom
            if stacked
            else QBoxLayout.Direction.LeftToRight
        )
        self._settings_scroll.set_stacked(stacked)
        self._view.setMinimumHeight(
            _STACKED_VIEW_MIN_HEIGHT if stacked else _VIEW_MIN_HEIGHT
        )
