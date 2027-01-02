"""Sayfa işlemleri: soldaki şerit, düzenleme ızgarası ve sağdaki panel."""

import sys
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIntValidator, QKeySequence
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.application.editing.pages import PageKind, SessionPage
from pdf_reme.presentation.editor.controls import (
    Action,
    Caption,
    ToolButton,
    attach_menu,
    panel_head,
    refresh_controls,
    scrolling,
    tr,
    value_label,
)
from pdf_reme.presentation.editor.document_state import DocumentState
from pdf_reme.presentation.editor.page_list import PageList, PageModel
from pdf_reme.presentation.editor.text_panel import panel_width
from pdf_reme.presentation.stylesheet import scaled_text

_STRIP_WIDTH = 172
_FOLDED_WIDTH = 46
_STRIP_CELL, _STRIP_THUMBNAIL = QSize(156, 178), QSize(96, 130)
_GRID_CELL, _GRID_THUMBNAIL = QSize(188, 244), QSize(138, 196)
_ACTION_WIDTH = 124
# Uzun dosya adı paneli genişletmez; ortasından kısalır.
_FACT_WIDTH = 136
# Uzun seçimde konumların tamamı sıralanmaz.
_LISTED_POSITIONS = 8
_POINTS_PER_INCH, _MM_PER_INCH = 72, 25.4
_QUARTER_TURN = 90
_LAST_POSITION = sys.maxsize
_GRID_SCALES = (0.65, 0.8, 1.0, 1.35, 1.8, 2.4)
_POSITION_FIELD = QSize(56, 30)


@dataclass(frozen=True)
class PageActions:
    """Seçili sayfalara (yoksa bulunulan sayfaya) uygulanan işlemler."""

    # Derece; saat yönünde artı.
    rotate: Callable[[int], object]
    # Öne (-1) veya arkaya (1).
    nudge: Callable[[int], object]
    # İlk seçili sayfanın yeni sırası, sıfırdan; belgeyi aşarsa sona.
    move_to: Callable[[int], object]
    duplicate: Action
    delete: Action
    add_blank: Action
    add_from_pdf: Action


def fill_page_menu(menu: QMenu, actions: PageActions) -> None:
    for key, action in (
        ("edit.page.rotate_left", lambda: actions.rotate(-_QUARTER_TURN)),
        ("edit.page.rotate_right", lambda: actions.rotate(_QUARTER_TURN)),
        ("edit.page.duplicate", actions.duplicate),
        ("", None),
        ("edit.page.move_first", lambda: actions.move_to(0)),
        ("edit.page.move_last", lambda: actions.move_to(_LAST_POSITION)),
        ("", None),
        ("edit.page.add_blank_after", actions.add_blank),
        ("edit.page.add_pdf_after", actions.add_from_pdf),
        ("", None),
    ):
        if action is None:
            menu.addSeparator()
        else:
            menu.addAction(tr(key), action)

    shortcut = QKeySequence(QKeySequence.StandardKey.Delete).toString(
        QKeySequence.SequenceFormat.NativeText
    )
    menu.addAction(f"{tr('edit.page.delete')}\t{shortcut}", actions.delete)


class PageStrip(QFrame):
    """Belgenin solundaki sayfa şeridi; ince bir çubuğa daralır."""

    folded_changed = Signal()

    def __init__(self, model: PageModel, actions: PageActions) -> None:
        super().__init__()

        self.setObjectName("editorPages")
        self.pages = PageList(
            model,
            channel="strip",
            cell=_STRIP_CELL,
            thumbnail=_STRIP_THUMBNAIL,
            is_grid=False,
        )
        self._is_folded = False

        head = QHBoxLayout()
        head.setContentsMargins(14, 6, 6, 6)
        head.setSpacing(2)
        head.addWidget(Caption("edit.pages.title", "editorHead"))
        head.addStretch()
        add = ToolButton("fa5s.plus", "edit.page.add")
        attach_menu(add, lambda menu: _fill_add_menu(menu, actions))
        head.addWidget(add)
        head.addWidget(
            ToolButton(
                "fa5s.angle-double-left",
                "edit.pages.fold",
                lambda: self.set_folded(True),
            )
        )

        foot = QHBoxLayout()
        foot.setContentsMargins(10, 6, 10, 6)
        foot.setSpacing(2)

        for icon, key, action, is_danger in (
            (
                "fa5s.undo",
                "edit.page.rotate_left",
                lambda: actions.rotate(-_QUARTER_TURN),
                False,
            ),
            (
                "fa5s.redo",
                "edit.page.rotate_right",
                lambda: actions.rotate(_QUARTER_TURN),
                False,
            ),
            ("fa5s.clone", "edit.page.duplicate", actions.duplicate, False),
            ("fa5s.trash-alt", "edit.page.delete", actions.delete, True),
        ):
            foot.addWidget(ToolButton(icon, key, action, is_danger=is_danger))
            foot.addStretch()

        self._open = QWidget()
        column = QVBoxLayout(self._open)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(head)
        column.addWidget(self.pages, 1)
        column.addLayout(foot)

        self._folded = QWidget()
        narrow = QVBoxLayout(self._folded)
        narrow.setContentsMargins(6, 6, 6, 6)
        narrow.addWidget(
            ToolButton(
                "fa5s.angle-double-right",
                "edit.pages.unfold",
                lambda: self.set_folded(False),
            )
        )
        narrow.addStretch()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._open)
        layout.addWidget(self._folded)
        self._apply_fold()

    @property
    def is_folded(self) -> bool:
        return self._is_folded

    def set_folded(self, is_folded: bool) -> None:
        if is_folded != self._is_folded:
            self._is_folded = is_folded
            self._apply_fold()
            self.folded_changed.emit()

    def refresh(self) -> None:
        refresh_controls(self)
        self.pages.setAccessibleName(tr("edit.pages.list"))
        self.pages.refresh()
        self._apply_fold()

    def _apply_fold(self) -> None:
        self._open.setVisible(not self._is_folded)
        self._folded.setVisible(self._is_folded)
        self.setFixedWidth(
            scaled_text(_FOLDED_WIDTH if self._is_folded else _STRIP_WIDTH)
        )


class PageGrid(QFrame):
    """Sayfaları toplu düzenleme görünümü."""

    def __init__(self, model: PageModel) -> None:
        super().__init__()

        self.setObjectName("editorBoard")
        self.pages = PageList(
            model,
            channel="grid",
            cell=_GRID_CELL,
            thumbnail=_GRID_THUMBNAIL,
            is_grid=True,
        )
        self._scale = _GRID_SCALES.index(1.0)
        self._smaller = ToolButton(
            "fa5s.search-minus",
            "edit.pages.smaller",
            lambda: self.step_size(-1),
        )
        self._larger = ToolButton(
            "fa5s.search-plus",
            "edit.pages.larger",
            lambda: self.step_size(1),
        )
        self.pages.zoom_requested.connect(self.step_size)
        self._count = value_label("editorHead")
        self._clear = ToolButton(
            "fa5s.times",
            "edit.pages.clear_selection",
            self.pages.clearSelection,
            is_labelled=True,
        )

        head = QHBoxLayout()
        head.setContentsMargins(22, 8, 16, 4)
        head.addWidget(self._count)
        head.addSpacing(10)
        head.addWidget(
            ToolButton(
                "fa5s.check-double",
                "edit.pages.select_all",
                self.pages.selectAll,
                is_labelled=True,
            )
        )
        head.addWidget(self._clear)
        head.addStretch()
        head.addWidget(self._smaller)
        head.addWidget(self._larger)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(head)
        layout.addWidget(self.pages, 1)

    def show_count(self, selected: int, total: int) -> None:
        self._count.setText(
            tr("edit.pages.selected", count=selected)
            if selected
            else tr("edit.pages.total", count=total)
        )
        self._clear.setVisible(bool(selected))

    def step_size(self, step: int) -> None:
        """Küçük resimleri bir kademe büyütür (1) veya küçültür (-1)."""
        last = len(_GRID_SCALES) - 1
        self._scale = max(0, min(last, self._scale + step))
        scale = _GRID_SCALES[self._scale]
        margin = _GRID_CELL - _GRID_THUMBNAIL
        thumbnail = _GRID_THUMBNAIL * scale
        self.pages.set_sizes(thumbnail + margin, thumbnail)
        self._smaller.setEnabled(self._scale > 0)
        self._larger.setEnabled(self._scale < last)

    def refresh(self) -> None:
        refresh_controls(self)
        self.pages.setAccessibleName(tr("edit.pages.list"))
        self.pages.refresh()


class PagePanel(QFrame):
    """Seçili sayfaların bilgisi ve işlemleri."""

    close_requested = Signal()

    def __init__(self, actions: PageActions) -> None:
        super().__init__()

        self.setObjectName("editorPanel")
        self.setFixedWidth(panel_width())
        self._facts = QGridLayout()
        self._facts.setHorizontalSpacing(12)
        self._facts.setVerticalSpacing(8)
        self._facts.setColumnStretch(1, 1)
        self._rows = [
            (value_label("editorLabel"), value_label(wraps=True))
            for _ in range(4)
        ]

        for row, labels in enumerate(self._rows):
            for column, label in enumerate(labels):
                self._facts.addWidget(
                    label, row, column, Qt.AlignmentFlag.AlignTop
                )

        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(16, 0, 16, 14)
        column.setSpacing(0)
        column.addLayout(self._facts)
        column.addSpacing(16)

        self._position = QLineEdit()
        self._position.setObjectName("editorPageField")
        self._position.setFixedSize(_POSITION_FIELD)
        self._position.returnPressed.connect(self._move)
        self._move_to = actions.move_to
        self._move_button = ToolButton(
            "fa5s.arrow-right",
            "edit.page.move_to",
            self._move,
            is_labelled=True,
        )
        place = QHBoxLayout()
        place.setSpacing(8)
        place.addWidget(Caption("edit.page.move_to_position"))
        place.addWidget(self._position)
        place.addWidget(self._move_button)
        place.addStretch()

        for title, *rows in _panel_groups(actions):
            _add_group(
                column,
                title,
                rows,
                place if title == "edit.page.move" else None,
            )

        column.addStretch()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(
            panel_head(
                Caption("edit.page.title", "editorHead"),
                ToolButton(
                    "fa5s.angle-double-right",
                    "edit.panel.collapse",
                    self.close_requested.emit,
                ),
            )
        )
        layout.addWidget(scrolling(body), 1)

    def show_pages(self, state: DocumentState, rows: list[int]) -> None:
        facts = (
            _page_facts(state.page_at(rows[0]), rows[0], state.page_count)
            if len(rows) == 1
            else _selection_facts(rows)
        )

        self._position.setValidator(
            QIntValidator(1, state.page_count, self._position)
        )

        if not self._position.hasFocus():
            self._position.setText(str(rows[0] + 1))

        for index, (label, value) in enumerate(self._rows):
            is_used = index < len(facts)
            label.setVisible(is_used)
            value.setVisible(is_used)

            if is_used:
                name, text = facts[index]
                label.setText(name)
                value.setText(
                    value.fontMetrics().elidedText(
                        text,
                        Qt.TextElideMode.ElideMiddle,
                        scaled_text(_FACT_WIDTH),
                    )
                )
                value.setToolTip(text)

    def refresh(self) -> None:
        self.setFixedWidth(panel_width())
        refresh_controls(self)
        self._position.setAccessibleName(tr("edit.page.move_to_position"))

    def _move(self) -> None:
        if self._position.hasAcceptableInput():
            self._move_to(int(self._position.text()) - 1)


def _fill_add_menu(menu: QMenu, actions: PageActions) -> None:
    menu.addAction(tr("edit.page.blank"), actions.add_blank)
    menu.addAction(tr("edit.page.from_pdf"), actions.add_from_pdf)


def _panel_groups(
    actions: PageActions,
) -> list[tuple[str | tuple[ToolButton, ToolButton], ...]]:
    def button(
        icon: str, key: str, tip: str, action: Action, *, danger: bool = False
    ) -> ToolButton:
        made = ToolButton(
            icon,
            key,
            action,
            tip_key=tip,
            is_labelled=True,
            is_danger=danger,
        )
        made.setMinimumWidth(_ACTION_WIDTH)

        return made

    return [
        (
            "edit.page.rotate",
            (
                button(
                    "fa5s.undo",
                    "edit.page.left",
                    "edit.page.rotate_left",
                    lambda: actions.rotate(-_QUARTER_TURN),
                ),
                button(
                    "fa5s.redo",
                    "edit.page.right",
                    "edit.page.rotate_right",
                    lambda: actions.rotate(_QUARTER_TURN),
                ),
            ),
        ),
        (
            "edit.page.move",
            (
                button(
                    "fa5s.arrow-up",
                    "edit.page.earlier",
                    "edit.page.move_earlier",
                    lambda: actions.nudge(-1),
                ),
                button(
                    "fa5s.arrow-down",
                    "edit.page.later",
                    "edit.page.move_later",
                    lambda: actions.nudge(1),
                ),
            ),
            (
                button(
                    "fa5s.angle-double-up",
                    "edit.page.first",
                    "edit.page.move_first",
                    lambda: actions.move_to(0),
                ),
                button(
                    "fa5s.angle-double-down",
                    "edit.page.last",
                    "edit.page.move_last",
                    lambda: actions.move_to(_LAST_POSITION),
                ),
            ),
        ),
        (
            "edit.page.selection",
            (
                button(
                    "fa5s.clone",
                    "edit.page.duplicate",
                    "edit.page.duplicate",
                    actions.duplicate,
                ),
                button(
                    "fa5s.trash-alt",
                    "edit.page.delete",
                    "edit.page.delete",
                    actions.delete,
                    danger=True,
                ),
            ),
        ),
        (
            "edit.page.add",
            (
                button(
                    "fa5s.file",
                    "edit.page.blank",
                    "edit.page.add_blank_after",
                    actions.add_blank,
                ),
                button(
                    "fa5s.file-import",
                    "edit.page.from_pdf",
                    "edit.page.add_pdf_after",
                    actions.add_from_pdf,
                ),
            ),
        ),
    ]


def _add_group(
    column: QVBoxLayout,
    title: str,
    rows: list[tuple[ToolButton, ToolButton]],
    last: QHBoxLayout | None = None,
) -> None:
    column.addWidget(Caption(title))
    column.addSpacing(4)

    for buttons in rows:
        row = QHBoxLayout()
        row.setSpacing(4)

        for button in buttons:
            row.addWidget(button, 1)

        column.addLayout(row)

    if last is not None:
        column.addSpacing(6)
        column.addLayout(last)

    column.addSpacing(14)


def _page_facts(
    page: SessionPage, row: int, total: int
) -> list[tuple[str, str]]:
    origin = page.origin
    width, height = (
        round(side * _MM_PER_INCH / _POINTS_PER_INCH)
        for side in page.geometry.physical_size
    )

    if origin.kind is PageKind.BLANK:
        source = tr("edit.page.new_blank")
    elif origin.kind is PageKind.INSERTED:
        source = tr(
            "edit.page.from_file",
            name=origin.source_name,
            page=origin.source_page,
        )
    else:
        source = str(origin.source_page or tr("edit.page.new_blank"))

    return [
        (tr("edit.page.position"), f"{row + 1} / {total}"),
        (tr("edit.page.original"), source),
        (tr("edit.page.size"), f"{width} × {height} mm"),
        (tr("edit.page.rotation"), f"{page.geometry.rotation}°"),
    ]


def _selection_facts(rows: list[int]) -> list[tuple[str, str]]:
    positions = ", ".join(str(row + 1) for row in rows[:_LISTED_POSITIONS])

    if len(rows) > _LISTED_POSITIONS:
        positions += "…"

    return [
        (
            tr("edit.page.selection"),
            tr("edit.pages.total", count=len(rows)),
        ),
        (tr("edit.page.position"), positions or "–"),
    ]
