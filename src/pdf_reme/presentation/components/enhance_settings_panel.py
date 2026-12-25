"""İyileştirme ayarları: profil, gelişmiş değerler, sayfa seçimi, çıktı adı.
Ekrandaki durumun `ScanEnhancementOptions` karşılığını da üretir."""

from collections.abc import Callable

import qtawesome as qta
from PySide6.QtCore import QLocale, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.application.enhancement.options import (
    MAX_LEVEL,
    MAX_SKEW_ANGLE,
    MAX_THRESHOLD,
    MAX_TONE,
    MIN_LEVEL,
    MIN_THRESHOLD,
    MIN_TONE,
    ColorMode,
    DeskewMode,
    EdgeMode,
    EnhancementProfile,
    ImageAdjustments,
    ScanEnhancementOptions,
    ThresholdMode,
)
from pdf_reme.application.enhancement.presets import PROFILE_ADJUSTMENTS
from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.backend_gateway import OperationError
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.pages.split_page import _format_page_ranges
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.widgets.option_check_box import OptionCheckBox

_ANGLE_DECIMALS = 1
# Kaydırıcı tam sayı tuttuğu için açı onda bir derece cinsindendir.
_ANGLE_SCALE = 10**_ANGLE_DECIMALS
_LEVEL_SLIDERS = (
    ("background", MIN_LEVEL, MAX_LEVEL),
    ("denoise", MIN_LEVEL, MAX_LEVEL),
    ("sharpness", MIN_LEVEL, MAX_LEVEL),
    ("brightness", MIN_TONE, MAX_TONE),
    ("contrast", MIN_TONE, MAX_TONE),
)
# Siyah-beyazda tonu eşik belirler.
_TONE_SLIDERS = ("brightness", "contrast")
_PAGE_MODES = ("all", "selected")


class _Slider(QSlider):
    """Sayfa kaydırılırken tekerlek değeri değiştirmez."""

    def __init__(self, minimum: int, maximum: int) -> None:
        super().__init__(Qt.Orientation.Horizontal)

        self.setObjectName("opSlider")
        self.setRange(minimum, maximum)
        # Sol uçtan dolgu, iki yönlü (±) aralıkta yanıltır.
        self.setProperty("filled", minimum >= 0)
        self.setPageStep(max(1, (maximum - minimum) // 10))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def wheelEvent(self, event) -> None:
        event.ignore()


class _AngleSpinBox(QDoubleSpinBox):
    def __init__(self) -> None:
        super().__init__()

        self.setObjectName("opInput")
        self.setFixedHeight(34)
        self.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.setDecimals(_ANGLE_DECIMALS)
        self.setSingleStep(1 / _ANGLE_SCALE)
        self.setRange(-MAX_SKEW_ANGLE, MAX_SKEW_ANGLE)
        self.setSuffix("°")
        self.setKeyboardTracking(False)

    def wheelEvent(self, event) -> None:
        event.ignore()


class _SliderRow(QWidget):
    """Başlık, anlık değer ve kaydırıcı."""

    changed = Signal()

    def __init__(self, minimum: int, maximum: int) -> None:
        super().__init__()

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)

        self.caption = QLabel()
        self.caption.setObjectName("opFieldLabel")

        self.value_label = QLabel()
        self.value_label.setObjectName("opHint")

        header = QHBoxLayout()
        header.addWidget(self.caption, 1)
        header.addWidget(self.value_label)

        self.slider = _Slider(minimum, maximum)
        self.slider.valueChanged.connect(self._on_changed)
        self.caption.setBuddy(self.slider)

        column.addLayout(header)
        column.addWidget(self.slider)

        self.value_label.setText(str(self.slider.value()))

    def value(self) -> int:
        return self.slider.value()

    def set_value(self, value: int) -> None:
        """Değişiklik sinyali vermez."""
        self.slider.blockSignals(True)
        self.slider.setValue(value)
        self.slider.blockSignals(False)
        self.value_label.setText(str(value))

    def set_title(self, title: str) -> None:
        self.caption.setText(title)
        self.slider.setAccessibleName(title)

    def _on_changed(self, value: int) -> None:
        self.value_label.setText(str(value))
        self.changed.emit()


class _ChoiceGrid(QWidget):
    """Metinleri kesilmesin diye ızgaraya dizilen tek seçimli düğmeler."""

    chosen = Signal(str)

    def __init__(self, keys: tuple[str, ...], columns: int) -> None:
        super().__init__()

        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)

        group = QButtonGroup(self)
        self.buttons: dict[str, QPushButton] = {}

        for index, key in enumerate(keys):
            button = QPushButton()
            button.setObjectName("opSegment")
            button.setProperty("segmentPosition", "single")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, choice=key: self.chosen.emit(choice)
            )
            group.addButton(button)
            grid.addWidget(button, index // columns, index % columns)
            self.buttons[key] = button

        self.set_value(keys[0])

    def value(self) -> str:
        return next(
            key for key, button in self.buttons.items() if button.isChecked()
        )

    def set_value(self, key: str) -> None:
        self.buttons[key].setChecked(True)


def _checked_key(buttons: dict[str, QPushButton]) -> str:
    return next(key for key, button in buttons.items() if button.isChecked())


def _hint_label(object_name: str = "opHint") -> QLabel:
    label = QLabel()
    label.setObjectName(object_name)
    label.setWordWrap(True)

    return label


def _card() -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("opCard")

    layout = QVBoxLayout(card)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(12)

    return card, layout


class EnhanceSettingsPanel(QWidget):
    # Önizlemeyi etkileyen bir ayar değişti.
    changed = Signal()
    # Sayfa seçimi veya çıktı adı değişti.
    selection_changed = Signal()
    page_toggle_requested = Signal()

    def __init__(
        self,
        make_segment: Callable,
        make_field: Callable,
        make_line_edit: Callable,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)

        self.setObjectName("dashboardContent")

        self._language_manager = get_language_manager()
        self._theme_manager = get_theme_manager()
        self._make_segment = make_segment
        self._make_field = make_field
        self._make_line_edit = make_line_edit
        self._auto_values = ImageAdjustments()
        self._page_total = 0
        self._current_page = 1

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 10, 0)
        layout.setSpacing(12)
        layout.addWidget(self._build_profile_card())
        layout.addWidget(self._build_output_card())
        layout.addStretch(1)

        self._load_adjustments(self._auto_values)
        self._sync_visibility()

    # ------------------------------------------------------------------
    # Yerleşim
    # ------------------------------------------------------------------

    def _build_profile_card(self) -> QFrame:
        card, layout = _card()

        self.profile_caption = QLabel()
        self.profile_caption.setObjectName("opFieldLabel")

        self.profile_grid = _ChoiceGrid(
            tuple(profile.value for profile in EnhancementProfile), 2
        )
        self.profile_grid.chosen.connect(self._on_profile_chosen)

        self.profile_hint = _hint_label()

        self.advanced_toggle = QPushButton()
        self.advanced_toggle.setObjectName("opSecondaryButton")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advanced_toggle.toggled.connect(self._on_advanced_toggled)

        self.advanced_box = self._build_advanced()
        self.advanced_box.hide()

        for widget in (
            self.profile_caption,
            self.profile_grid,
            self.profile_hint,
            self.advanced_toggle,
            self.advanced_box,
        ):
            layout.addWidget(widget)

        return card

    def _build_advanced(self) -> QWidget:
        box = QWidget()

        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        color_field, self.color_caption, self.color_buttons = (
            self._make_segment(tuple(mode.value for mode in ColorMode))
        )
        layout.addWidget(color_field)

        self.sliders: dict[str, _SliderRow] = {}

        for key, minimum, maximum in _LEVEL_SLIDERS:
            row = _SliderRow(minimum, maximum)
            row.changed.connect(self._on_value_changed)
            layout.addWidget(row)
            self.sliders[key] = row

        for button in self.color_buttons.values():
            button.clicked.connect(self._on_value_changed)

        layout.addWidget(self._build_threshold_box())

        deskew_field, self.deskew_caption, self.deskew_buttons = (
            self._make_segment(tuple(mode.value for mode in DeskewMode))
        )
        self.deskew_buttons[DeskewMode.AUTO.value].setChecked(True)

        for button in self.deskew_buttons.values():
            button.clicked.connect(self._on_layout_option_changed)

        layout.addWidget(deskew_field)
        layout.addWidget(self._build_angle_box())

        self.edges_grid = _ChoiceGrid(tuple(mode.value for mode in EdgeMode), 1)
        self.edges_grid.set_value(EdgeMode.CLEAN.value)
        self.edges_grid.chosen.connect(self._on_layout_option_changed)
        edges_field, self.edges_caption = self._make_field(self.edges_grid)
        layout.addWidget(edges_field)

        self.raster_check = OptionCheckBox()
        self.raster_check.toggled.connect(self._on_layout_option_changed)
        self.raster_info = _hint_label("opWarning")
        layout.addWidget(self.raster_check)
        layout.addWidget(self.raster_info)

        return box

    def _build_threshold_box(self) -> QWidget:
        self.threshold_box = QWidget()

        column = QVBoxLayout(self.threshold_box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)

        mode_field, self.threshold_caption, self.threshold_buttons = (
            self._make_segment(tuple(mode.value for mode in ThresholdMode))
        )

        for button in self.threshold_buttons.values():
            button.clicked.connect(self._on_value_changed)

        self.threshold_row = _SliderRow(MIN_THRESHOLD, MAX_THRESHOLD)
        self.threshold_row.changed.connect(self._on_value_changed)

        column.addWidget(mode_field)
        column.addWidget(self.threshold_row)

        return self.threshold_box

    def _build_angle_box(self) -> QWidget:
        self.angle_box = QWidget()

        column = QVBoxLayout(self.angle_box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)

        self.angle_input = _AngleSpinBox()
        self.angle_input.valueChanged.connect(self._on_angle_entered)
        angle_field, self.angle_caption = self._make_field(self.angle_input)
        self.angle_caption.setBuddy(self.angle_input)

        limit = round(MAX_SKEW_ANGLE * _ANGLE_SCALE)
        self.angle_slider = _Slider(-limit, limit)
        self.angle_slider.valueChanged.connect(self._on_angle_slid)

        # Sol uç saat yönü (negatif), sağ uç tersi (pozitif).
        self.clockwise_label = _hint_label()
        self.counter_label = _hint_label()
        self.counter_label.setAlignment(Qt.AlignmentFlag.AlignRight)

        ends = QHBoxLayout()
        ends.addWidget(self.clockwise_label, 1)
        ends.addWidget(self.counter_label, 1)

        self.angle_hint = _hint_label()

        column.addWidget(angle_field)
        column.addWidget(self.angle_slider)
        column.addLayout(ends)
        column.addWidget(self.angle_hint)

        return self.angle_box

    def _build_output_card(self) -> QFrame:
        card, layout = _card()

        pages_field, self.pages_caption, self.page_buttons = self._make_segment(
            _PAGE_MODES
        )

        for button in self.page_buttons.values():
            button.clicked.connect(self._on_selection_changed)

        self.pages_box = QWidget()
        column = QVBoxLayout(self.pages_box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)

        self.pages_input = self._make_line_edit()
        self.pages_input.textChanged.connect(self._on_selection_changed)
        self.pages_hint = _hint_label()
        self.pages_error = _hint_label("opWarning")

        self.page_toggle_button = QPushButton()
        self.page_toggle_button.setObjectName("opSecondaryButton")
        self.page_toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.page_toggle_button.clicked.connect(self.page_toggle_requested)

        for widget in (
            self.pages_input,
            self.pages_hint,
            self.pages_error,
            self.page_toggle_button,
        ):
            column.addWidget(widget)

        self.name_input = self._make_line_edit()
        self.name_input.textChanged.connect(self.selection_changed)
        name_field, self.name_caption = self._make_field(self.name_input)
        self.name_caption.setBuddy(self.name_input)

        layout.addWidget(pages_field)
        layout.addWidget(self.pages_box)
        layout.addWidget(name_field)

        return card

    # ------------------------------------------------------------------
    # Değerler
    # ------------------------------------------------------------------

    def profile(self) -> EnhancementProfile:
        return EnhancementProfile(self.profile_grid.value())

    def _adjustments(self) -> ImageAdjustments:
        levels = {key: row.value() for key, row in self.sliders.items()}

        return ImageAdjustments(
            color_mode=ColorMode(_checked_key(self.color_buttons)),
            threshold_mode=ThresholdMode(
                _checked_key(self.threshold_buttons)
            ),
            threshold=self.threshold_row.value(),
            **levels,
        )

    def options(self) -> ScanEnhancementOptions:
        """Sayfa seçimi hariç seçenekler (bkz. `selected_pages`)."""
        profile = self.profile()
        deskew = DeskewMode(_checked_key(self.deskew_buttons))

        return ScanEnhancementOptions(
            profile=profile,
            adjustments=(
                None
                if profile is EnhancementProfile.AUTO
                else self._adjustments()
            ),
            deskew=deskew,
            angle=(
                self.angle_input.value()
                if deskew is DeskewMode.MANUAL
                else 0.0
            ),
            edges=EdgeMode(self.edges_grid.value()),
            allow_page_raster=self.raster_check.isChecked(),
        )

    def selected_pages(self) -> tuple[bool, tuple[int, ...] | None]:
        """(geçerli mi, sayfalar); bütün sayfalar için sayfalar None."""
        if _checked_key(self.page_buttons) == "all":
            return True, None

        try:
            pages = backend_gateway.parse_page_selection(
                self.pages_input.text(), self._page_total
            )
        except OperationError:
            return False, None

        if not pages:
            return False, None

        return True, tuple(sorted(set(pages)))

    def show_auto_values(self, adjustments: ImageAdjustments | None) -> None:
        """Otomatik profilde önizlenen sayfaya seçilen değerleri gösterir."""
        if adjustments is None:
            return

        self._auto_values = adjustments

        if self.profile() is EnhancementProfile.AUTO:
            self._load_adjustments(adjustments)
            self._sync_visibility()

    def set_pages(self, total: int, current: int) -> None:
        self._page_total = total
        self._current_page = current
        self._update_selection_texts()

    def toggle_current_page(self) -> None:
        valid, pages = self.selected_pages()
        selected = set(pages) if valid and pages else set()
        selected ^= {self._current_page}
        self.pages_input.setText(_format_page_ranges(selected))

    def reset(self) -> None:
        """Ayarları varsayılana döndürür; çıktı adı korunur."""
        self.profile_grid.set_value(EnhancementProfile.AUTO.value)
        self._auto_values = ImageAdjustments()
        self._load_adjustments(self._auto_values)
        self.deskew_buttons[DeskewMode.AUTO.value].setChecked(True)
        self._set_angle(0.0)
        self.edges_grid.set_value(EdgeMode.CLEAN.value)

        self.raster_check.blockSignals(True)
        self.raster_check.setChecked(False)
        self.raster_check.blockSignals(False)

        self.page_buttons["all"].setChecked(True)
        self.pages_input.blockSignals(True)
        self.pages_input.clear()
        self.pages_input.blockSignals(False)

        self._sync_visibility()
        self._update_profile_hint()
        self._update_selection_texts()

    def _load_adjustments(self, values: ImageAdjustments) -> None:
        self.color_buttons[values.color_mode.value].setChecked(True)
        self.threshold_buttons[values.threshold_mode.value].setChecked(True)
        self.threshold_row.set_value(values.threshold)

        for key, row in self.sliders.items():
            row.set_value(getattr(values, key))

    def _set_angle(self, angle: float) -> None:
        for widget, value in (
            (self.angle_input, angle),
            (self.angle_slider, round(angle * _ANGLE_SCALE)),
        ):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)

    # ------------------------------------------------------------------
    # Olaylar
    # ------------------------------------------------------------------

    def _on_profile_chosen(self, key: str) -> None:
        profile = EnhancementProfile(key)

        if profile is EnhancementProfile.AUTO:
            self._load_adjustments(self._auto_values)
        elif profile in PROFILE_ADJUSTMENTS:
            self._load_adjustments(PROFILE_ADJUSTMENTS[profile])

        self._sync_visibility()
        self._update_profile_hint()
        self.changed.emit()

    def _on_value_changed(self) -> None:
        self.profile_grid.set_value(EnhancementProfile.CUSTOM.value)
        self._sync_visibility()
        self._update_profile_hint()
        self.changed.emit()

    def _on_layout_option_changed(self) -> None:
        self._sync_visibility()
        self.changed.emit()

    def _on_angle_slid(self, value: int) -> None:
        self._set_angle(value / _ANGLE_SCALE)
        self.changed.emit()

    def _on_angle_entered(self, angle: float) -> None:
        self._set_angle(angle)
        self.changed.emit()

    def _on_selection_changed(self) -> None:
        self._sync_visibility()
        self._update_selection_texts()
        self.selection_changed.emit()

    def _on_advanced_toggled(self, shown: bool) -> None:
        self.advanced_box.setVisible(shown)
        self._apply_toggle_icon()

    def _sync_visibility(self) -> None:
        black_white = (
            _checked_key(self.color_buttons) == ColorMode.BLACK_WHITE.value
        )
        tr = self._language_manager.tr

        self.threshold_box.setVisible(black_white)
        self.threshold_row.setVisible(
            _checked_key(self.threshold_buttons) == ThresholdMode.MANUAL.value
        )

        for key in _TONE_SLIDERS:
            row = self.sliders[key]
            row.setEnabled(not black_white)
            row.setToolTip(tr("enhance.tone_disabled") if black_white else "")

        self.angle_box.setVisible(
            _checked_key(self.deskew_buttons) == DeskewMode.MANUAL.value
        )
        self.pages_box.setVisible(
            _checked_key(self.page_buttons) == "selected"
        )

    # ------------------------------------------------------------------
    # i18n / tema
    # ------------------------------------------------------------------

    def _update_profile_hint(self) -> None:
        self.profile_hint.setText(
            self._language_manager.tr(
                f"enhance.profile_hint.{self.profile_grid.value()}"
            )
        )

    def _update_selection_texts(self) -> None:
        tr = self._language_manager.tr
        valid, pages = self.selected_pages()
        text = self.pages_input.text().strip()
        hint = error = ""

        if pages:
            hint = tr("enhance.pages.count").format(
                count=len(pages), total=self._page_total
            )
        elif not text:
            hint = tr("enhance.pages.hint")
        elif not valid:
            error = tr("enhance.pages.invalid").format(total=self._page_total)

        for label, value in ((self.pages_hint, hint), (self.pages_error, error)):
            label.setText(value)
            label.setVisible(bool(value))

        included = bool(pages) and self._current_page in pages
        self.page_toggle_button.setText(
            tr(
                "enhance.pages.remove_current"
                if included
                else "enhance.pages.add_current"
            ).format(page=self._current_page)
        )

    def retranslate_ui(self) -> None:
        tr = self._language_manager.tr

        self.profile_caption.setText(tr("enhance.profile"))

        for key, button in self.profile_grid.buttons.items():
            button.setText(tr(f"enhance.profile.{key}"))
            button.setToolTip(tr(f"enhance.profile_hint.{key}"))

        self.advanced_toggle.setText(tr("enhance.advanced"))

        for caption, key, buttons in (
            (self.color_caption, "color", self.color_buttons),
            (self.threshold_caption, "threshold", self.threshold_buttons),
            (self.deskew_caption, "deskew", self.deskew_buttons),
            (self.pages_caption, "pages", self.page_buttons),
        ):
            caption.setText(tr(f"enhance.{key}"))

            for choice, button in buttons.items():
                button.setText(tr(f"enhance.{key}.{choice}"))

        for key, row in self.sliders.items():
            row.set_title(tr(f"enhance.{key}"))

        self.threshold_row.set_title(tr("enhance.threshold_value"))
        self.angle_caption.setText(tr("enhance.angle"))
        self.angle_input.setAccessibleName(tr("enhance.angle"))
        self.angle_slider.setAccessibleName(tr("enhance.angle"))
        self.angle_input.setLocale(
            QLocale(self._language_manager.current_language)
        )
        self.clockwise_label.setText(tr("enhance.angle.clockwise"))
        self.counter_label.setText(tr("enhance.angle.counter"))
        self.angle_hint.setText(tr("enhance.angle.hint"))

        self.edges_caption.setText(tr("enhance.edges"))

        for key, button in self.edges_grid.buttons.items():
            button.setText(tr(f"enhance.edges.{key}"))

        self.raster_check.setText(tr("enhance.raster_check"))
        self.raster_info.setText(tr("enhance.raster_info"))
        self.pages_input.setPlaceholderText(tr("enhance.pages.placeholder"))
        self.pages_input.setAccessibleName(tr("enhance.pages"))
        self.name_caption.setText(tr("enhance.output_name"))
        self.name_input.setAccessibleName(tr("enhance.output_name"))

        self._sync_visibility()
        self._update_profile_hint()
        self._update_selection_texts()

    def _apply_toggle_icon(self) -> None:
        self.advanced_toggle.setIcon(
            qta.icon(
                "fa5s.chevron-up"
                if self.advanced_toggle.isChecked()
                else "fa5s.chevron-down",
                color=self._theme_manager.icon_color(),
            )
        )

    def apply_theme(self) -> None:
        self._apply_toggle_icon()
