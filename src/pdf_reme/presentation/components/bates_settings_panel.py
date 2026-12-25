"""Numaralandırma ayarları: numara biçimi, konum, sayfalar, gelişmiş
görünüm ve çıktı adı. Ekrandaki durumun `BatesOptions` karşılığını da
üretir."""

from collections.abc import Callable

import qtawesome as qta
from PySide6.QtCore import QRegularExpression, Qt, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.application.bates.options import (
    BLACK,
    MAX_AFFIX_LENGTH,
    MAX_DIGITS,
    MAX_FONT_SIZE,
    MAX_MARGIN_MM,
    MAX_OPACITY,
    MAX_START,
    MAX_STEP,
    MIN_DIGITS,
    MIN_FONT_SIZE,
    MIN_OPACITY,
    MIN_STEP,
    WHITE,
    BatesFont,
    BatesFormat,
    BatesOptions,
    BatesPosition,
    BatesStyle,
    PageScope,
    is_valid_affix,
)
from pdf_reme.application.bates.overlap import OverlapReport
from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.backend_gateway import OperationError
from pdf_reme.presentation.components.settings_widgets import (
    ChoiceGrid,
    SliderRow,
    checked_key,
    hint_label,
    settings_card,
)
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.widgets.color_choice import ColorChoice
from pdf_reme.presentation.widgets.elided_label import ElidedLabel
from pdf_reme.presentation.widgets.option_check_box import OptionCheckBox

_TEXT_COLORS = {
    "black": BLACK,
    "gray": (90, 90, 90),
    "red": (200, 30, 30),
    "blue": (25, 70, 170),
    "green": (20, 120, 60),
}
_BACKGROUND_COLORS = {
    "white": WHITE,
    "light_gray": (232, 234, 238),
    "yellow": (255, 244, 170),
}
# Biçim geçersizken örnek numaranın yerinde görünür.
_NO_EXAMPLE = "—"


class BatesSettingsPanel(QWidget):
    # Numaraları veya görünümü etkileyen bir ayar değişti.
    changed = Signal()
    name_changed = Signal()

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
        self._defaults = BatesOptions()
        self._page_total = 0
        self._multiple = False
        self._overlap: OverlapReport | None = None
        self._is_checking_overlap = False
        # Toplu değer yüklenirken sinyaller birleştirilir.
        self._loading = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 10, 0)
        layout.setSpacing(12)
        layout.addWidget(self._build_format_card())
        layout.addWidget(self._build_position_card())
        layout.addWidget(self._build_pages_card())
        layout.addWidget(self._build_advanced_card())
        layout.addWidget(self._build_output_card())
        layout.addStretch(1)

        self._connect_signals()
        self.reset()

    # ------------------------------------------------------------------
    # Yerleşim
    # ------------------------------------------------------------------

    def _build_format_card(self) -> QFrame:
        card, layout = settings_card()

        self.example_caption = QLabel()
        self.example_caption.setObjectName("opHint")
        self.example_label = ElidedLabel()
        self.example_label.setObjectName("batesExample")

        self.prefix_input = self._make_line_edit()
        self.suffix_input = self._make_line_edit()

        for affix_input in (self.prefix_input, self.suffix_input):
            affix_input.setMaxLength(MAX_AFFIX_LENGTH)

        self.start_input = self._make_number_input(MAX_START)
        self.digits_row = SliderRow(MIN_DIGITS, MAX_DIGITS)
        self.format_error = hint_label("opWarning")

        prefix_field, self.prefix_caption = self._make_field(self.prefix_input)
        suffix_field, self.suffix_caption = self._make_field(self.suffix_input)
        start_field, self.start_caption = self._make_field(self.start_input)

        affixes = QHBoxLayout()
        affixes.setSpacing(10)
        affixes.addWidget(prefix_field, 1)
        affixes.addWidget(suffix_field, 1)

        layout.addWidget(self.example_caption)
        layout.addWidget(self.example_label)
        layout.addLayout(affixes)
        layout.addWidget(start_field)
        layout.addWidget(self.digits_row)
        layout.addWidget(self.format_error)

        return card

    def _build_position_card(self) -> QFrame:
        card, layout = settings_card()

        self.position_grid = ChoiceGrid(
            tuple(position.value for position in BatesPosition), 3
        )
        position_field, self.position_caption = self._make_field(
            self.position_grid
        )
        self.size_row = SliderRow(MIN_FONT_SIZE, MAX_FONT_SIZE)

        self.overlap_hint = hint_label()
        self.overlap_warning = hint_label("opWarning")
        self.suggestion_button = QPushButton()
        self.suggestion_button.setObjectName("opSecondaryButton")
        self.suggestion_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.suggestion_button.clicked.connect(self._use_suggestion)
        self.avoid_check = OptionCheckBox()

        layout.addWidget(position_field)
        layout.addWidget(self.overlap_hint)
        layout.addWidget(self.overlap_warning)
        layout.addWidget(self.suggestion_button)
        layout.addWidget(self.avoid_check)
        layout.addWidget(self.size_row)

        return card

    def _build_pages_card(self) -> QFrame:
        card, layout = settings_card()

        self.scope_grid = ChoiceGrid(
            tuple(scope.value for scope in PageScope), 2
        )
        scope_field, self.scope_caption = self._make_field(self.scope_grid)

        self.pages_input = self._make_line_edit()
        self.pages_hint = hint_label()
        self.pages_error = hint_label("opWarning")

        self.pages_box = QWidget()
        column = QVBoxLayout(self.pages_box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addWidget(self.pages_input)
        column.addWidget(self.pages_hint)
        column.addWidget(self.pages_error)

        self.count_skipped_check = OptionCheckBox()

        layout.addWidget(scope_field)
        layout.addWidget(self.pages_box)
        layout.addWidget(self.count_skipped_check)

        return card

    def _build_advanced_card(self) -> QFrame:
        card, layout = settings_card()

        self.advanced_toggle = QPushButton()
        self.advanced_toggle.setObjectName("opSecondaryButton")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advanced_toggle.toggled.connect(self._on_advanced_toggled)

        self.advanced_box = QWidget()
        column = QVBoxLayout(self.advanced_box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)

        self.step_input = self._make_number_input(MAX_STEP)
        step_field, self.step_caption = self._make_field(self.step_input)
        self.step_error = hint_label("opWarning")

        font_field, self.font_caption, self.font_buttons = self._make_segment(
            tuple(font.value for font in BatesFont)
        )
        self.bold_check = OptionCheckBox()

        self.color_choice = ColorChoice(_TEXT_COLORS)
        color_field, self.color_caption = self._make_field(self.color_choice)

        self.scale_check = OptionCheckBox()
        self.margin_x_row = SliderRow(0, MAX_MARGIN_MM)
        self.margin_y_row = SliderRow(0, MAX_MARGIN_MM)
        self.background_check = OptionCheckBox()
        self.background_choice = ColorChoice(_BACKGROUND_COLORS)
        self.opacity_row = SliderRow(MIN_OPACITY, MAX_OPACITY)

        for widget in (
            step_field,
            font_field,
            self.bold_check,
            color_field,
            self.scale_check,
            self.margin_x_row,
            self.margin_y_row,
            self.background_check,
            self.background_choice,
            self.opacity_row,
        ):
            column.addWidget(widget)

        self.advanced_box.hide()

        layout.addWidget(self.advanced_toggle)
        # Panel kapalıyken de görünür: geçersiz artış işlemi engeller.
        layout.addWidget(self.step_error)
        layout.addWidget(self.advanced_box)

        return card

    def _build_output_card(self) -> QFrame:
        card, layout = settings_card()

        self.restart_check = OptionCheckBox()
        self.name_input = self._make_line_edit()
        self.name_field, self.name_caption = self._make_field(self.name_input)
        self.output_hint = hint_label()

        layout.addWidget(self.restart_check)
        layout.addWidget(self.name_field)
        layout.addWidget(self.output_hint)

        return card

    def _make_number_input(self, maximum: int) -> QLineEdit:
        editor = self._make_line_edit()
        editor.setValidator(
            QRegularExpressionValidator(
                QRegularExpression(f"[0-9]{{0,{len(str(maximum))}}}"), editor
            )
        )

        return editor

    def _connect_signals(self) -> None:
        for editor in (
            self.prefix_input,
            self.suffix_input,
            self.start_input,
            self.step_input,
            self.pages_input,
        ):
            editor.textChanged.connect(self._on_changed)

        for row in self._slider_rows():
            row.changed.connect(self._on_changed)

        for grid in (self.position_grid, self.scope_grid):
            grid.chosen.connect(self._on_changed)

        for button in self.font_buttons.values():
            button.clicked.connect(self._on_changed)

        for check in self._checks():
            check.toggled.connect(self._on_changed)

        for choice in (self.color_choice, self.background_choice):
            choice.changed.connect(self._on_changed)

        self.name_input.textChanged.connect(self.name_changed)

    def _slider_rows(self) -> tuple[SliderRow, ...]:
        return (
            self.digits_row,
            self.size_row,
            self.margin_x_row,
            self.margin_y_row,
            self.opacity_row,
        )

    def _checks(self) -> tuple[OptionCheckBox, ...]:
        return (
            self.bold_check,
            self.background_check,
            self.count_skipped_check,
            self.restart_check,
            self.scale_check,
            self.avoid_check,
        )

    # ------------------------------------------------------------------
    # Değerler
    # ------------------------------------------------------------------

    @property
    def restarts(self) -> bool:
        return self._multiple and self.restart_check.isChecked()

    def style_options(self) -> BatesStyle:
        return BatesStyle(
            position=BatesPosition(self.position_grid.value()),
            margin_x_mm=self.margin_x_row.value(),
            margin_y_mm=self.margin_y_row.value(),
            font=BatesFont(checked_key(self.font_buttons)),
            font_size=self.size_row.value(),
            bold=self.bold_check.isChecked(),
            color=self.color_choice.value(),
            background=(
                self.background_choice.value()
                if self.background_check.isChecked()
                else None
            ),
            opacity=self.opacity_row.value(),
            scale_with_page=self.scale_check.isChecked(),
            avoid_overlap=self.avoid_check.isChecked(),
        )

    def options(self) -> BatesOptions | None:
        """Ekrandaki seçenekler; geçersiz bir alan varsa None."""
        scope = PageScope(self.scope_grid.value())
        pages = self._custom_pages() if scope is PageScope.CUSTOM else None

        if (
            self._format_problem()
            or self._step() is None
            or (scope is PageScope.CUSTOM and not pages)
        ):
            return None

        return BatesOptions(
            format=self._format(),
            style=self.style_options(),
            start=int(self.start_input.text()),
            step=self._step(),
            scope=scope,
            pages=pages,
            restart_per_document=self.restarts,
            count_skipped_pages=(
                scope is not PageScope.ALL
                and self.count_skipped_check.isChecked()
            ),
        )

    def _format(self) -> BatesFormat:
        return BatesFormat(
            self.prefix_input.text(),
            self.suffix_input.text(),
            self.digits_row.value(),
        )

    def _format_problem(self) -> str:
        """Numara biçimindeki sorunun açıklaması; sorun yoksa boş."""
        tr = self._language_manager.tr
        affixes = (self.prefix_input.text(), self.suffix_input.text())

        if not all(is_valid_affix(affix) for affix in affixes):
            return tr("bates.invalid.affix")

        text_format = self._format()
        missing = backend_gateway.unsupported_bates_characters(
            text_format.prefix + text_format.suffix, self.style_options()
        )

        if missing:
            return tr("bates.invalid.characters").format(
                characters=" ".join(missing)
            )

        if not self.start_input.text():
            return tr("bates.invalid.start")

        return ""

    def _step(self) -> int | None:
        text = self.step_input.text()
        valid = text and MIN_STEP <= int(text) <= MAX_STEP

        return int(text) if valid else None

    def _custom_pages(self) -> frozenset[int] | None:
        try:
            pages = backend_gateway.parse_page_selection(
                self.pages_input.text(), self._page_total
            )
        except OperationError:
            return None

        return frozenset(pages) or None

    def set_documents(self, count: int, page_total: int) -> None:
        """`page_total`: en uzun belgenin sayfa sayısı."""
        self._multiple = count > 1
        self._page_total = page_total
        self._sync()

    def reset(self) -> None:
        """Ayarları varsayılana döndürür; çıktı adı korunur."""
        defaults = self._defaults
        style = defaults.style
        self._loading = True

        self.prefix_input.setText(defaults.format.prefix)
        self.suffix_input.setText(defaults.format.suffix)
        self.start_input.setText(str(defaults.start))
        self.step_input.setText(str(defaults.step))
        self.pages_input.clear()
        self.position_grid.set_value(style.position.value)
        self.scope_grid.set_value(defaults.scope.value)
        self.font_buttons[style.font.value].setChecked(True)
        self.color_choice.reset()
        self.background_choice.reset()

        for row, value in zip(
            self._slider_rows(),
            (
                defaults.format.digits,
                style.font_size,
                style.margin_x_mm,
                style.margin_y_mm,
                style.opacity,
            ),
        ):
            row.set_value(value)

        for check in self._checks():
            check.setChecked(False)

        self._loading = False
        self._on_changed()

    # ------------------------------------------------------------------
    # Olaylar
    # ------------------------------------------------------------------

    def _on_changed(self) -> None:
        if self._loading:
            return

        self._sync()
        self.changed.emit()

    def set_overlap(
        self,
        report: OverlapReport | None,
        *,
        checking: bool,
    ) -> None:
        """`report` yoksa ve denetim sürmüyorsa durum gösterilmez."""
        self._overlap = report
        self._is_checking_overlap = checking
        self._show_overlap()

    def _show_overlap(self) -> None:
        tr = self._language_manager.tr
        report = self._overlap
        hint = warning = suggestion = ""

        if self._is_checking_overlap:
            hint = tr("bates.overlap.checking")
        elif report is not None:
            hint, warning = self._overlap_texts(report)

            if report.suggestion and not self.avoid_check.isChecked():
                suggestion = tr("bates.overlap.suggestion").format(
                    position=tr(f"bates.position.{report.suggestion.value}"),
                    count=report.suggestion_overlapping,
                )

        for widget, text in (
            (self.overlap_hint, hint),
            (self.overlap_warning, warning),
            (self.suggestion_button, suggestion),
        ):
            widget.setText(text)
            widget.setVisible(bool(text))

    def _overlap_texts(self, report: OverlapReport) -> tuple[str, str]:
        """(bilgi, uyarı)"""
        tr = self._language_manager.tr
        hints, warnings = [], []
        remaining = report.overlapping

        if self.avoid_check.isChecked():
            remaining -= report.movable

            if report.movable:
                hints.append(
                    tr("bates.overlap.moved").format(count=report.movable)
                )

            if remaining:
                warnings.append(
                    tr("bates.overlap.no_space").format(count=remaining)
                )
        elif remaining:
            warnings.append(
                tr("bates.overlap.found").format(
                    count=remaining, total=report.page_count
                )
            )

        if report.unread:
            warnings.append(
                tr("bates.overlap.unread").format(count=report.unread)
            )

        if not hints and not warnings:
            hints.append(tr("bates.overlap.none"))

        return " ".join(hints), " ".join(warnings)

    def _use_suggestion(self) -> None:
        if self._overlap is not None and self._overlap.suggestion:
            self.position_grid.set_value(self._overlap.suggestion.value)
            self._on_changed()

    def _on_advanced_toggled(self, shown: bool) -> None:
        self.advanced_box.setVisible(shown)
        self._apply_toggle_icon()

    def _sync(self) -> None:
        """Görünürlük, örnek numara ve hata metinleri."""
        tr = self._language_manager.tr
        scope = PageScope(self.scope_grid.value())
        horizontal, vertical = self._used_margins()

        self.pages_box.setVisible(scope is PageScope.CUSTOM)
        self.count_skipped_check.setVisible(scope is not PageScope.ALL)
        self.restart_check.setVisible(self._multiple)
        self.name_field.setVisible(not self._multiple)
        self.output_hint.setVisible(self._multiple)
        self.background_choice.setVisible(self.background_check.isChecked())
        self.margin_x_row.setEnabled(horizontal)
        self.margin_y_row.setEnabled(vertical)

        problem = self._format_problem()

        self.example_label.setText(
            _NO_EXAMPLE
            if problem
            else self._format().text(int(self.start_input.text()))
        )

        pages = self._custom_pages()
        text = self.pages_input.text().strip()
        hint = (
            tr("bates.pages.count").format(count=len(pages))
            if pages
            else tr("bates.pages.hint")
        )
        invalid = bool(text) and not pages
        self.pages_hint.setText(hint)
        self.pages_hint.setVisible(not invalid)

        for label, message in (
            (self.format_error, problem),
            (
                self.pages_error,
                tr("bates.invalid.pages").format(total=self._page_total)
                if invalid
                else "",
            ),
            (
                self.step_error,
                ""
                if self._step()
                else tr("bates.invalid.step").format(
                    low=MIN_STEP, high=MAX_STEP
                ),
            ),
        ):
            label.setText(message)
            label.setVisible(bool(message))

    def _used_margins(self) -> tuple[bool, bool]:
        """Ortalanan yönde kenar boşluğu kullanılmaz."""
        vertical, horizontal = self.position_grid.value().split("_")

        return horizontal != "center", vertical != "middle"

    # ------------------------------------------------------------------
    # i18n / tema
    # ------------------------------------------------------------------

    def retranslate_ui(self) -> None:
        tr = self._language_manager.tr

        for label, key in (
            (self.example_caption, "example"),
            (self.prefix_caption, "prefix"),
            (self.suffix_caption, "suffix"),
            (self.start_caption, "start"),
            (self.position_caption, "position"),
            (self.scope_caption, "pages"),
            (self.step_caption, "step"),
            (self.font_caption, "font"),
            (self.color_caption, "color"),
            (self.name_caption, "output_name"),
            (self.output_hint, "output_hint"),
            (self.advanced_toggle, "advanced"),
            (self.bold_check, "bold"),
            (self.background_check, "background"),
            (self.count_skipped_check, "count_skipped"),
            (self.restart_check, "restart"),
            (self.scale_check, "scale_with_page"),
            (self.avoid_check, "avoid_overlap"),
        ):
            label.setText(tr(f"bates.{key}"))

        for row, key in (
            (self.digits_row, "digits"),
            (self.size_row, "font_size"),
            (self.margin_x_row, "margin_x"),
            (self.margin_y_row, "margin_y"),
            (self.opacity_row, "opacity"),
        ):
            row.set_title(tr(f"bates.{key}"))

        for editor, key in (
            (self.prefix_input, "prefix"),
            (self.suffix_input, "suffix"),
            (self.start_input, "start"),
            (self.step_input, "step"),
            (self.pages_input, "pages"),
            (self.name_input, "output_name"),
        ):
            editor.setAccessibleName(tr(f"bates.{key}"))

        self.prefix_input.setPlaceholderText(tr("bates.prefix.placeholder"))
        self.suffix_input.setPlaceholderText(tr("bates.suffix.placeholder"))
        self.pages_input.setPlaceholderText(tr("bates.pages.placeholder"))

        for buttons, key in (
            (self.position_grid.buttons, "position"),
            (self.scope_grid.buttons, "scope"),
            (self.font_buttons, "font"),
        ):
            for choice, button in buttons.items():
                button.setText(tr(f"bates.{key}.{choice}"))

        for choice in (self.color_choice, self.background_choice):
            choice.set_texts(
                {key: tr(f"bates.color.{key}") for key in choice.buttons},
                tr("bates.color.custom"),
            )

        self._sync()
        self._show_overlap()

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

        for choice in (self.color_choice, self.background_choice):
            choice.update()
