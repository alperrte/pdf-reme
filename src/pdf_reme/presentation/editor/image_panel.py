"""Sağdaki görsel özellikleri: belgedeki seçili görsel ve eklenmekte olan
görsel aynı paneli kullanır."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QMenu,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.application.editing.image_layout import Alignment, FitMode
from pdf_reme.application.editing.images import (
    ExportMode,
    ImageAction,
    ImageFormat,
)
from pdf_reme.presentation.editor.controls import (
    Caption,
    Choice,
    PushButton,
    ToolButton,
    attach_menu,
    panel_head,
    refresh_controls,
    scrolling,
    separator,
    tool_height,
    tr,
    value_label,
)
from pdf_reme.presentation.editor.image_drafts import DraftMode
from pdf_reme.presentation.editor.palette import tones
from pdf_reme.presentation.editor.shortcuts import Command, key_label
from pdf_reme.presentation.editor.text_panel import panel_width

_LENGTH_MAX = 99_999
_LENGTH_MIN = 0.1
_HISTORY_KEYS = (
    QKeySequence.StandardKey.Undo,
    QKeySequence.StandardKey.Redo,
)
_ICON = 32
_ALIGNMENTS = {
    alignment: f"edit.image.align_{alignment.name.lower()}"
    for alignment in Alignment
}
_FITS = {
    fit: f"edit.image.fit_{fit.name.lower()}" for fit in FitMode
}
_TITLES = {
    DraftMode.SELECTED: "edit.image.title",
    DraftMode.CROP: "edit.image.crop_title",
    DraftMode.REPLACE: "edit.image.replace_title",
    DraftMode.INSERT: "edit.image.new_title",
}


class LengthUnit(Enum):
    """Uzunluk birimi ve puntosu."""

    MM = 72 / 25.4
    CM = 72 / 2.54
    PT = 1.0

    @property
    def decimals(self) -> int:
        return 2 if self is LengthUnit.CM else 1


@dataclass(frozen=True)
class ImagePanelView:
    """Panelde gösterilen her şey; uzunluklar punto."""

    mode: DraftMode
    x: float
    y: float
    width: float
    height: float
    # Görsel henüz okunmadıysa None.
    pixels: tuple[int, int] | None = None
    format: ImageFormat | None = None
    has_transparency: bool = False
    resolution: int = 0
    is_shared: bool = False
    is_cropped: bool = False
    fit: FitMode = FitMode.FIT
    message: str = ""
    # Yapılamayan işlemlerin nedeni.
    refusals: Mapping[ImageAction, str] = field(default_factory=dict)
    # "Uygula" ve "Vazgeç" gösterilir.
    is_waiting: bool = False
    can_apply: bool = False
    # Uygulamak, uyarıya rağmen sürdürmek anlamına gelir.
    needs_consent: bool = False


class ImagePanel(QFrame):
    # Alanın adı (x, y, width, height) ve punto değeri.
    geometry_changed = Signal(str, float)
    ratio_locked = Signal(bool)
    # Saat yönünün tersine çeyrek dönüş sayısı.
    turn_requested = Signal(int)
    # Yatay (True) veya dikey çevirme.
    flip_requested = Signal(bool)
    crop_requested = Signal()
    crop_cleared = Signal()
    align_requested = Signal(object)
    fit_chosen = Signal(object)
    replace_requested = Signal()
    duplicate_requested = Signal()
    export_requested = Signal(object)
    delete_requested = Signal()
    apply_requested = Signal()
    cancel_requested = Signal()
    close_requested = Signal()

    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("editorPanel")
        self._view: ImagePanelView | None = None

        self._title = value_label("editorHead")
        self._facts = {
            name: value_label() for name in ("pixels", "format", "alpha", "dpi")
        }
        self._shared = Caption("edit.image.shared", "editorSmall", wraps=True)
        self._message = value_label("editorNote", wraps=True)
        self._fit = Choice()
        self._unit = Choice()
        self._boxes = {
            name: LengthBox() for name in ("x", "y", "width", "height")
        }
        self._lock = ToolButton(
            "fa5s.link", "edit.image.keep_ratio", is_checkable=True
        )
        self._lock.setChecked(True)
        self._turns = [
            ToolButton(
                name, key, lambda step=step: self.turn_requested.emit(step)
            )
            for name, key, step in (
                ("fa5s.undo-alt", "edit.image.turn_left", 1),
                ("fa5s.redo-alt", "edit.image.turn_right", -1),
            )
        ]
        self._flips = [
            ToolButton(
                name, key, lambda is_x=is_x: self.flip_requested.emit(is_x)
            )
            for name, key, is_x in (
                ("fa5s.arrows-alt-h", "edit.image.flip_horizontal", True),
                ("fa5s.arrows-alt-v", "edit.image.flip_vertical", False),
            )
        ]
        self._crop = ToolButton(
            "fa5s.crop-alt", "edit.image.crop", self.crop_requested.emit
        )
        self._clear_crop = PushButton(
            "edit.image.clear_crop", self.crop_cleared.emit
        )
        self._alignments = [
            _AlignButton(
                alignment,
                key,
                lambda one=alignment: self.align_requested.emit(one),
            )
            for alignment, key in _ALIGNMENTS.items()
        ]
        self._replace = ToolButton(
            "fa5s.exchange-alt",
            "edit.image.replace",
            self.replace_requested.emit,
            is_labelled=True,
        )
        self._duplicate = ToolButton(
            "fa5s.clone",
            "edit.image.duplicate",
            self.duplicate_requested.emit,
            shortcut=key_label(Command.DUPLICATE),
            is_labelled=True,
        )
        self._export = ToolButton(
            "fa5s.file-export", "edit.image.export", is_labelled=True
        )
        attach_menu(
            self._export,
            lambda menu: fill_export_menu(menu, self.export_requested.emit),
        )
        self._delete = ToolButton(
            "fa5s.trash-alt",
            "edit.image.delete",
            self.delete_requested.emit,
            shortcut="Del",
            is_labelled=True,
            is_danger=True,
        )
        self._cancel = PushButton(
            "edit.cancel", self.cancel_requested.emit
        )
        self._apply = PushButton(
            "edit.text.apply", self.apply_requested.emit, is_primary=True
        )

        self._build()
        self._connect()
        self.refresh()

    @property
    def keeps_ratio(self) -> bool:
        return self._lock.isChecked()

    def show_view(self, view: ImagePanelView) -> None:
        self._view = view
        mode = view.mode
        self._title.setText(tr(_TITLES[mode]))
        self._show_facts(view)
        self._show_lengths(view)
        self._message.setText(view.message)
        self._message.setVisible(bool(view.message))
        self._shared.setVisible(view.is_shared and mode is DraftMode.SELECTED)
        self._fit.blockSignals(True)
        self._fit.setCurrentIndex(self._fit.findData(view.fit))
        self._fit.blockSignals(False)
        self._clear_crop.setEnabled(view.is_cropped)

        for section, modes in self._sections.items():
            section.setVisible(mode in modes)

        for action, controls in {
            ImageAction.TRANSFORM: (
                *self._boxes.values(),
                self._lock,
                *self._turns,
                *self._flips,
                *self._alignments,
            ),
            ImageAction.CROP: (self._crop,),
            ImageAction.REPLACE: (self._replace,),
            ImageAction.DUPLICATE: (self._duplicate,),
            ImageAction.EXPORT: (self._export,),
            ImageAction.DELETE: (self._delete,),
        }.items():
            _allow(controls, view.refusals.get(action, ""))

        self._buttons.setVisible(view.is_waiting)
        self._apply.setEnabled(view.can_apply)
        self._apply.setText(
            tr("edit.image.apply_anyway" if view.needs_consent
               else "edit.text.apply")
        )

    def refresh(self) -> None:
        """Dil, tema veya yazı boyutu değişince."""
        self.setFixedWidth(panel_width())
        refresh_controls(self)

        for name, box in self._boxes.items():
            box.setFixedHeight(tool_height())
            box.setAccessibleName(tr(f"edit.image.{name}"))
            box.setToolTip(tr(f"edit.image.{name}"))

        self._unit.setAccessibleName(tr("edit.image.unit"))
        self._unit.setToolTip(tr("edit.image.unit"))
        self._fit.setAccessibleName(tr("edit.image.fit"))
        chosen = self._unit.currentData() or LengthUnit.MM
        _fill(
            self._unit,
            {
                unit: f"edit.image.unit_{unit.name.lower()}"
                for unit in LengthUnit
            },
            chosen,
        )
        _fill(self._fit, _FITS, self._fit.currentData() or FitMode.FIT)

        if self._view:
            self.show_view(self._view)

    def _show_facts(self, view: ImagePanelView) -> None:
        facts = (
            {
                "pixels": tr(
                    "edit.image.pixels_value",
                    width=view.pixels[0],
                    height=view.pixels[1],
                ),
                "format": (
                    tr("edit.image.format_bitmap")
                    if view.format is ImageFormat.BITMAP
                    else view.format.value
                ),
                "alpha": tr(
                    "edit.image.transparent"
                    if view.has_transparency
                    else "edit.image.opaque"
                ),
                "dpi": tr("edit.image.dpi_value", value=view.resolution),
            }
            if view.pixels
            else {}
        )

        for name, label in self._facts.items():
            label.setText(facts.get(name, "…"))

    def _show_lengths(self, view: ImagePanelView) -> None:
        unit = self._unit.currentData()

        for name, box in self._boxes.items():
            box.blockSignals(True)
            box.setDecimals(unit.decimals)
            box.setValue(getattr(view, name) / unit.value)
            box.blockSignals(False)

    @property
    def has_typed(self) -> bool:
        """Alanda yazılıp onaylanmamış uzunluk var mı?"""
        return any(box.is_typed for box in self._boxes.values())

    def accept_typed(self) -> None:
        for box in self._boxes.values():
            if box.is_typed:
                box.interpretText()

    # ------------------------------------------------------------------
    # Kurulum

    def _build(self) -> None:
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(16, 0, 16, 8)
        column.setSpacing(0)
        column.addWidget(self._message)

        facts = QGridLayout()
        facts.setHorizontalSpacing(10)
        facts.setVerticalSpacing(4)
        facts.setColumnStretch(1, 1)

        for row, (name, label) in enumerate(self._facts.items()):
            facts.addWidget(Caption(f"edit.image.{name}"), row, 0)
            facts.addWidget(label, row, 1)

        info = _section("edit.image.info", facts, self._shared)
        fit = _section("edit.image.fit", self._fit)
        crop = _section(
            "",
            Caption("edit.image.crop_hint", "editorSmall", wraps=True),
            self._clear_crop,
            Caption("edit.image.crop_keeps", "editorSmall", wraps=True),
        )

        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)

        for index, (name, box) in enumerate(self._boxes.items()):
            row, place = divmod(index, 2)
            grid.addWidget(
                Caption(f"edit.image.{name}_short"), row, place * 2
            )
            grid.addWidget(box, row, place * 2 + 1)
            grid.setColumnStretch(place * 2 + 1, 1)

        extra = _row(self._unit, None, self._lock)
        layout_ = _section("edit.image.layout", grid, extra)
        transform = _section(
            "edit.image.transform",
            _row(
                *self._turns,
                separator(height=20),
                *self._flips,
                separator(height=20),
                self._crop,
                None,
            ),
        )
        alignment = _section(
            "edit.image.alignment",
            _row(
                *self._alignments[:3],
                separator(height=20),
                *self._alignments[3:],
                None,
            ),
        )
        actions = QGridLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(4)

        for index, button in enumerate(
            (self._replace, self._duplicate, self._export, self._delete)
        ):
            actions.addWidget(
                button,
                index // 2,
                index % 2,
                Qt.AlignmentFlag.AlignLeft,
            )

        operations = _section("edit.image.actions", actions)
        drafted = {DraftMode.SELECTED, DraftMode.REPLACE, DraftMode.INSERT}
        self._sections = {
            crop: {DraftMode.CROP},
            fit: {DraftMode.REPLACE},
            layout_: set(DraftMode) - {DraftMode.CROP},
            transform: drafted,
            alignment: drafted,
            operations: {DraftMode.SELECTED},
            info: drafted,
        }

        # Sık kullanılanlar, paneli kaydırmadan görünür.
        for section in self._sections:
            column.addWidget(section)

        column.addStretch()

        self._buttons = QWidget()
        buttons = QHBoxLayout(self._buttons)
        buttons.setContentsMargins(16, 8, 16, 14)
        buttons.setSpacing(8)
        buttons.addWidget(self._cancel, 1)
        buttons.addWidget(self._apply, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(
            panel_head(
                self._title,
                ToolButton(
                    "fa5s.angle-double-right",
                    "edit.panel.collapse",
                    self.close_requested.emit,
                ),
            )
        )
        layout.addWidget(scrolling(body), 1)
        layout.addWidget(self._buttons)

    def _connect(self) -> None:
        for name, box in self._boxes.items():
            box.valueChanged.connect(
                lambda value, name=name: self.geometry_changed.emit(
                    name, value * self._unit.currentData().value
                )
            )

        self._unit.activated.connect(
            lambda _: self._view and self._show_lengths(self._view)
        )
        self._lock.clicked.connect(self.ratio_locked)
        self._fit.activated.connect(
            lambda _: self.fit_chosen.emit(self._fit.currentData())
        )


def fill_export_menu(menu: QMenu, export: object) -> None:
    menu.setToolTipsVisible(True)

    for mode in ExportMode:
        key = f"edit.image.export_{mode.name.lower()}"
        action = menu.addAction(tr(key), lambda mode=mode: export(mode))
        action.setToolTip(tr(f"{key}_tip"))


class LengthBox(QDoubleSpinBox):
    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("editorField")
        self.setRange(-_LENGTH_MAX, _LENGTH_MAX)
        self.setButtonSymbols(self.ButtonSymbols.NoButtons)
        # Yazılırken her rakam ayrı bir uzunluk sayılmaz.
        self.setKeyboardTracking(False)
        # Qt ilk değeri yazmaz; boş alan, yazılmakta olan sayılırdı.
        self.lineEdit().setText(self.textFromValue(self.value()))

    def textFromValue(self, value: float) -> str:
        text = self.locale().toString(value, "f", self.decimals())
        point = self.locale().decimalPoint()

        return text.rstrip("0").rstrip(point) if point in text else text

    @property
    def is_typed(self) -> bool:
        return self.valueFromText(self.text()) != self.value()

    def event(self, event: QEvent) -> bool:
        # Onaylanan değer belgededir: geri alma da belgenindir. Yazılmakta
        # olanı ise alanın kendisi geri alır.
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and any(map(event.matches, _HISTORY_KEYS))
            and not self.is_typed
        ):
            event.ignore()
            return False

        return super().event(event)

    def wheelEvent(self, event: object) -> None:
        # Paneli kaydırırken uzunluk değişmesin.
        event.ignore()


class _AlignButton(ToolButton):
    """İkon ailesinde nesne hizalama işaretleri yok; burada çizilir."""

    def __init__(self, alignment: Alignment, *args: object) -> None:
        self._alignment = alignment
        super().__init__("fa5s.square", *args)

    def refresh(self) -> None:
        super().refresh()
        result = QIcon()

        for mode, color, opacity in (
            (QIcon.Mode.Normal, tones().text, 1),
            (QIcon.Mode.Disabled, tones().muted, 0.45),
        ):
            result.addPixmap(
                _alignment_mark(self._alignment, color, opacity), mode
            )

        self.setIcon(result)


def _alignment_mark(
    alignment: Alignment, color: str, opacity: float
) -> QPixmap:
    mark = QPixmap(_ICON, _ICON)
    mark.fill(Qt.GlobalColor.transparent)
    painter = QPainter(mark)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setOpacity(opacity)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))

    if alignment in (Alignment.TOP, Alignment.MIDDLE, Alignment.BOTTOM):
        # Yatay çizgiye hizalananlar, dikeylerin yan çevrilmişidir.
        painter.translate(_ICON, 0)
        painter.rotate(90)

    line = {
        Alignment.LEFT: 2,
        Alignment.TOP: 2,
        Alignment.CENTER: 14.5,
        Alignment.MIDDLE: 14.5,
    }.get(alignment, 27)
    painter.drawRect(QRectF(line, 2, 3, 28))

    for top, length in ((7, 18), (18, 11)):
        left = {2: 7, 14.5: 16 - length / 2}.get(line, 25 - length)
        painter.drawRoundedRect(QRectF(left, top, length, 7), 1, 1)

    painter.end()

    return mark


def _section(title_key: str, *parts: object) -> QWidget:
    section = QWidget()
    column = QVBoxLayout(section)
    column.setContentsMargins(0, 0, 0, 16)
    column.setSpacing(6)

    if title_key:
        column.addWidget(Caption(title_key))

    for part in parts:
        if isinstance(part, QWidget):
            column.addWidget(part)
        else:
            column.addLayout(part)

    return section


def _row(*widgets: QWidget | None) -> QHBoxLayout:
    """`None` esneyen boşluktur."""
    row = QHBoxLayout()
    row.setSpacing(4)

    for widget in widgets:
        if widget is None:
            row.addStretch()
        else:
            row.addWidget(widget)

    return row


def _allow(controls: tuple[QWidget, ...], refusal: str) -> None:
    """Kapalı denetimin ipucu, nedenini söyler."""
    for control in controls:
        control.setEnabled(not refusal)

        if isinstance(control, ToolButton):
            control.show_reason(refusal)
        elif refusal:
            control.setToolTip(refusal)
        else:
            control.setToolTip(control.accessibleName())


def _fill(choice: Choice, keys: Mapping[Enum, str], chosen: Enum) -> None:
    choice.blockSignals(True)
    choice.clear()

    for value, key in keys.items():
        choice.addItem(tr(key), value)

    choice.setCurrentIndex(choice.findData(chosen))
    choice.blockSignals(False)
