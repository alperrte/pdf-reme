"""Editörün tek satırlık araç çubuğu."""

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QToolButton,
    QWidget,
)

from pdf_reme.presentation.editor.controls import (
    ToolButton,
    attach_menu,
    refresh_controls,
    separator,
    tool_height,
    tool_icon,
    tr,
)
from pdf_reme.presentation.editor.page_view import Tool
from pdf_reme.presentation.editor.palette import tones
from pdf_reme.presentation.editor.shortcuts import (
    Command,
    key_label,
    with_key,
)
from pdf_reme.presentation.stylesheet import scaled_text
from pdf_reme.presentation.theme import get_theme_manager

_VERTICAL_SPACE = 18
_NAME_WIDTH, _SHORT_NAME_WIDTH = 230, 118
# Sığan ilk düzen kullanılır: belge adının eni, araçların yazısı var mı,
# ikincil araçlar "diğer" menüsünde mi.
_ARRANGEMENTS = (
    (_NAME_WIDTH, True, False),
    (_SHORT_NAME_WIDTH, True, False),
    (_SHORT_NAME_WIDTH, True, True),
    (_SHORT_NAME_WIDTH, False, False),
    (_SHORT_NAME_WIDTH, False, True),
)
_PERCENT_WIDTH = 58
_ZOOM_CHOICES = (50, 75, 100, 125, 150, 200)
_CHEVRON = 10
_TOOLS = {
    Tool.SELECT: ("fa5s.mouse-pointer", "edit.tool.select"),
    Tool.HAND: ("fa5s.hand-paper", "edit.tool.hand"),
    Tool.EDIT: ("fa5s.i-cursor", "edit.tool.edit"),
    Tool.ADD: ("fa5s.font", "edit.tool.add"),
    Tool.IMAGE: ("fa5s.image", "edit.tool.image"),
}


class Toolbar(QFrame):
    main_menu_requested = Signal()
    open_requested = Signal()
    library_requested = Signal()
    close_requested = Signal()
    undo_requested = Signal()
    redo_requested = Signal()
    tool_chosen = Signal(object)
    pages_requested = Signal()
    # Uzaklaştır (-1) veya yakınlaştır (1).
    zoom_stepped = Signal(int)
    zoom_chosen = Signal(float)
    fit_page_requested = Signal()
    fit_width_requested = Signal()
    search_requested = Signal()
    help_requested = Signal()
    save_requested = Signal()

    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("editorBar")
        self._name = ""

        self._main_menu = ToolButton(
            "fa5s.bars", "edit.main_menu", self.main_menu_requested.emit
        )
        self._document = _NameButton()
        attach_menu(self._document, self._fill_document_menu)
        self._undo = ToolButton(
            "fa5s.reply",
            "edit.undo",
            self.undo_requested.emit,
            shortcut=key_label(Command.UNDO),
        )
        self._redo = ToolButton(
            "fa5s.share",
            "edit.redo",
            self.redo_requested.emit,
            shortcut=key_label(Command.REDO),
        )
        self._tools = {
            tool: ToolButton(
                icon,
                key,
                lambda tool=tool: self.tool_chosen.emit(tool),
                tip_key=f"{key}_tip",
                is_checkable=True,
            )
            for tool, (icon, key) in _TOOLS.items()
        }
        self._pages = ToolButton(
            "fa5s.th-large",
            "edit.pages.title",
            self.pages_requested.emit,
            tip_key="edit.pages.tip",
            is_checkable=True,
        )
        self._search = ToolButton(
            "fa5s.search",
            "edit.search.title",
            self.search_requested.emit,
            shortcut=key_label(Command.FIND),
            is_checkable=True,
        )
        self._zoom_out = ToolButton(
            "fa5s.minus",
            "edit.zoom.out",
            lambda: self.zoom_stepped.emit(-1),
            shortcut=key_label(Command.ZOOM_OUT),
        )
        self._percent = QToolButton()
        self._percent.setObjectName("editorTool")
        self._percent.setCursor(Qt.CursorShape.PointingHandCursor)
        attach_menu(self._percent, self._fill_zoom_menu)
        self._zoom_in = ToolButton(
            "fa5s.plus",
            "edit.zoom.in",
            lambda: self.zoom_stepped.emit(1),
            shortcut=key_label(Command.ZOOM_IN),
        )
        self._fit_page = ToolButton(
            "fa5s.compress",
            "edit.zoom.fit_page",
            self.fit_page_requested.emit,
            shortcut=key_label(Command.FIT_PAGE),
        )
        self._fit_width = ToolButton(
            "fa5s.arrows-alt-h",
            "edit.zoom.fit_width",
            self.fit_width_requested.emit,
        )
        self._more = ToolButton("fa5s.ellipsis-h", "edit.more")
        attach_menu(self._more, self._fill_more_menu)
        self.save = QPushButton()
        self.save.setObjectName("editorPrimary")
        self.save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save.clicked.connect(self.save_requested)
        # Geniş çubukta görünen, darda menüye inen araçlar.
        self._extras: tuple[QWidget, ...] = (
            self._tools[Tool.HAND],
            self._zoom_out,
            self._zoom_in,
            self._fit_page,
            self._fit_width,
        )

        self._build()
        self.refresh()

    def _build(self) -> None:
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 12, 0)
        row.setSpacing(3)

        def add_line() -> None:
            row.addSpacing(4)
            row.addWidget(separator(height=20))
            row.addSpacing(4)

        for group in (
            (self._main_menu, self._document),
            (self._undo, self._redo),
            tuple(self._tools.values()),
        ):
            for widget in group:
                row.addWidget(widget)

            add_line()

        row.addWidget(self._pages)
        row.addStretch()
        row.addWidget(self._search)
        row.addSpacing(4)

        for widget in (
            self._zoom_out,
            self._percent,
            self._zoom_in,
            self._fit_page,
            self._fit_width,
            self._more,
        ):
            row.addWidget(widget)

        row.addSpacing(8)
        row.addWidget(self.save)

    # ------------------------------------------------------------------
    # Durum

    def show_document(self, name: str) -> None:
        self._name = name
        self._adapt()

    def show_tool(self, tool: Tool, *, is_managing: bool) -> None:
        for candidate, button in self._tools.items():
            button.setChecked(candidate is tool and not is_managing)

        self._pages.setChecked(is_managing)

        for widget in (
            self._zoom_out,
            self._percent,
            self._zoom_in,
            self._fit_page,
            self._fit_width,
        ):
            widget.setEnabled(not is_managing)

    def show_search(self, *, is_open: bool) -> None:
        self._search.setChecked(is_open)

    def allow_content(self, is_allowed: bool) -> None:
        for tool in (Tool.EDIT, Tool.ADD, Tool.IMAGE):
            self._tools[tool].setEnabled(is_allowed)

    def show_history(self, *, can_undo: bool, can_redo: bool) -> None:
        self._undo.setEnabled(can_undo)
        self._redo.setEnabled(can_redo)

    def show_zoom(self, zoom: float) -> None:
        self._percent.setText(tr("common.percent", value=round(zoom * 100)))

    def set_save_enabled(self, is_enabled: bool) -> None:
        self.save.setEnabled(is_enabled)
        self._refresh_save()

    def refresh(self) -> None:
        refresh_controls(self)
        self.setFixedHeight(tool_height() + _VERTICAL_SPACE)
        self._document.setFixedHeight(tool_height())
        self._document.setIcon(tool_icon("fa5s.file-pdf"))
        self._percent.setFixedSize(
            scaled_text(_PERCENT_WIDTH), tool_height()
        )
        self._percent.setToolTip(tr("edit.zoom.choose"))
        self._percent.setAccessibleName(tr("edit.zoom.choose"))
        self.save.setFixedHeight(tool_height())
        self.save.setText(f"  {tr('edit.save.button')}")
        self.save.setToolTip(
            f"{tr('edit.save.title')} ({key_label(Command.SAVE)})"
        )
        self._refresh_save()
        self._adapt()

    def _refresh_save(self) -> None:
        self.save.setIcon(
            get_theme_manager().primary_icon("fa5s.save")
            if self.save.isEnabled()
            else tool_icon("fa5s.save", tones().muted)
        )

    def minimumSizeHint(self) -> QSize:
        # Yerleşim, genişlik belli olunca seçilir; o ana kadarki geniş hali
        # dar pencereyi büyütmesin.
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, event: object) -> None:
        super().resizeEvent(event)
        self._adapt()

    def _adapt(self) -> None:
        for arrangement in _ARRANGEMENTS:
            self._arrange(*arrangement)

            if self.layout().sizeHint().width() <= self.width():
                return

    def _arrange(
        self, name_width: int, is_labelled: bool, is_compact: bool
    ) -> None:
        for button in (
            self._tools[Tool.EDIT],
            self._tools[Tool.ADD],
            self._tools[Tool.IMAGE],
            self._pages,
        ):
            button.set_labelled(is_labelled)

        for widget in self._extras:
            widget.setVisible(not is_compact)

        self._more.setVisible(is_compact)
        self._document.show_name(self._name, name_width)

    # ------------------------------------------------------------------
    # Menüler

    def _fill_document_menu(self, menu: QMenu) -> None:
        menu.addAction(
            with_key(tr("edit.open_other"), Command.OPEN),
            self.open_requested.emit,
        )
        menu.addAction(
            tr("edit.open_from_library"), self.library_requested.emit
        )
        menu.addSeparator()
        menu.addAction(
            with_key(tr("edit.keys.title"), Command.HELP),
            self.help_requested.emit,
        )
        menu.addSeparator()
        menu.addAction(tr("edit.close_document"), self.close_requested.emit)

    def _fill_zoom_menu(self, menu: QMenu) -> None:
        for percent in _ZOOM_CHOICES:
            menu.addAction(
                tr("common.percent", value=percent),
                lambda zoom=percent / 100: self.zoom_chosen.emit(zoom),
            )

    def _fill_more_menu(self, menu: QMenu) -> None:
        hand = self._tools[Tool.HAND]
        action = menu.addAction(
            tr("edit.tool.hand"), lambda: self.tool_chosen.emit(Tool.HAND)
        )
        action.setCheckable(True)
        action.setChecked(hand.isChecked())
        menu.addSeparator()

        for text, run in (
            (
                with_key(tr("edit.zoom.in"), Command.ZOOM_IN),
                lambda: self.zoom_stepped.emit(1),
            ),
            (
                with_key(tr("edit.zoom.out"), Command.ZOOM_OUT),
                lambda: self.zoom_stepped.emit(-1),
            ),
            (
                with_key(tr("edit.zoom.fit_page"), Command.FIT_PAGE),
                self.fit_page_requested.emit,
            ),
            (tr("edit.zoom.fit_width"), self.fit_width_requested.emit),
        ):
            menu.addAction(text, run).setEnabled(self._percent.isEnabled())


class _NameButton(QToolButton):
    """Belge adı; sağındaki ok menüsü olduğunu gösterir."""

    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("editorName")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.setIconSize(QSize(17, 17))
        self._full_name = ""
        self._room = _NAME_WIDTH

    def show_name(self, name: str, room: int) -> None:
        self._full_name, self._room = name, room
        self.setToolTip(name)
        self.setAccessibleName(f"{tr('edit.document_menu')}: {name}")
        # Yazı tipi stil sayfasından gelir.
        self.ensurePolished()
        self.setText(
            " "
            + self.fontMetrics().elidedText(
                name, Qt.TextElideMode.ElideMiddle, room
            )
        )

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)

        if event.type() == QEvent.Type.FontChange and self._full_name:
            self.show_name(self._full_name, self._room)

    def paintEvent(self, event: object) -> None:
        super().paintEvent(event)

        tool_icon("fa5s.chevron-down", tones().muted).paint(
            QPainter(self),
            self.width() - 2 * _CHEVRON + 1,
            (self.height() - _CHEVRON) // 2,
            _CHEVRON,
            _CHEVRON,
        )
