import logging
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

from PySide6.QtCore import QLocale, QRegularExpression, Qt
from PySide6.QtGui import QIntValidator, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.application.color_mode import (
    ColorConversionSummary,
    ColorMode,
)
from pdf_reme.application.compression.options import (
    MAX_DPI,
    MAX_QUALITY,
    MIN_DPI,
    MIN_QUALITY,
    CompressionProfile,
    PdfCompressionOptions,
)
from pdf_reme.application.compression.presets import (
    STRONG_QUALITY_FLOOR,
    get_preset_options,
    quality_floor,
)
from pdf_reme.application.compression.result import CompressionForecast
from pdf_reme.application.compression.selection import MIN_SAVINGS_RATIO
from pdf_reme.application.compression.target_optimizer import TargetReachability
from pdf_reme.application.pdf_analysis import PdfAnalysisResult
from pdf_reme.presentation import app_settings, backend_gateway
from pdf_reme.presentation.backend_gateway import OperationError
from pdf_reme.presentation.document_format import file_version, localize_number
from pdf_reme.presentation.pages.pdf_tool_page import PdfToolPage
from pdf_reme.presentation.widgets.option_check_box import OptionCheckBox
from pdf_reme.presentation.widgets.task_runner import (
    SHUTDOWN_WAIT_MS,
    TaskRunner,
)

logger = logging.getLogger(__name__)

_PROFILES = tuple(profile.value for profile in CompressionProfile)
_COLOR_MODES = tuple(mode.value for mode in ColorMode)
_UNIT_BYTES = {"KB": 1024, "MB": 1024 * 1024}
# Birim değişince boyutu koruyacak kadar ondalık basamak.
_UNIT_DECIMALS = {"KB": 1, "MB": 4}
_TARGET_PATTERN = r"\d{0,9}([.,]\d{0,4})?"
_TARGET_INPUT_WIDTH = 180
_NUMBER_INPUT_MAX = 999
# Analizi bu nedenlerle reddedilen dosya sıkıştırılamaz.
_BLOCKING_REASONS = (
    "encrypted",
    "signed",
    "corrupt_pdf",
    "source_too_large",
)
_SCROLLBAR_GAP = 12


def _parse_int(text: str) -> int | None:
    return int(text) if text.isdecimal() else None


def _parse_decimal(text: str) -> float | None:
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


def _set_optional_text(label: QLabel, text: str) -> None:
    label.setText(text)
    label.setVisible(bool(text))


def _make_label(object_name: str) -> QLabel:
    label = QLabel()
    label.setObjectName(object_name)
    label.setWordWrap(True)

    return label


def _make_card() -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("opCard")

    layout = QVBoxLayout(card)
    layout.setContentsMargins(20, 18, 20, 18)

    return card, layout


class CompressPage(PdfToolPage):
    KEY = "compress"
    MULTIPLE = False
    ICON = "fa5s.compress-arrows-alt"
    REJECTS_SIGNED = True

    def _init_state(self) -> None:
        self._analysis_runner = TaskRunner(self)
        self._analysis_runner.succeeded.connect(self._on_analysis_succeeded)
        self._analysis_runner.errored.connect(self._on_analysis_errored)
        self._analysis_runner.cancelled.connect(self._resume_analysis)
        # Geç gelen eski sonuç bu sıra numarasıyla ayırt edilir.
        self._analysis_id = 0
        self._running_analysis_id = 0
        # Örnek sayfalara dayanan ön inceleme de olabilir; tam inceleme
        # arkasından gelir.
        self._analysis: PdfAnalysisResult | None = None
        self._analysis_error: str | None = None
        self._analyzed_color_mode = ColorMode.ORIGINAL
        self._quick_analysis_done = True
        self._file_version: tuple[int, int] | None = None
        # Seçili dosyanın tam incelemeleri; mod değişince yinelenmez.
        self._full_analyses: dict[ColorMode, PdfAnalysisResult] = {}
        self._custom_values: tuple[str, ...] | None = None
        self._unit = "MB"
        self._closing = False

    # ------------------------------------------------------------------
    # Yerleşim
    # ------------------------------------------------------------------

    def _build_content(self) -> QWidget:
        page = QWidget()

        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        content = QWidget()
        content.setObjectName("dashboardContent")

        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, _SCROLLBAR_GAP, 0)
        column.setSpacing(14)

        # Dosya satırı
        self._file_holder = QVBoxLayout()
        self._file_holder.setContentsMargins(0, 0, 0, 0)
        self._file_row: QWidget | None = None

        column.addLayout(self._file_holder)
        column.addWidget(self._build_estimate_card())
        column.addWidget(self._build_options_card())
        column.addStretch(1)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("dashboardScrollArea")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scroll.setWidget(content)

        # Eylem satırı kaydırılan alanın dışında, altta sabit durur.
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, _SCROLLBAR_GAP, 0)
        action_row.addStretch(1)

        self._compress_button = QPushButton()
        self._compress_button.setObjectName("opPrimaryButton")
        self._compress_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._compress_button.clicked.connect(self._on_compress)

        action_row.addWidget(self._compress_button)

        layout.addWidget(self._scroll, 1)
        layout.addLayout(action_row)

        self.apply_defaults()

        return page

    def _build_estimate_card(self) -> QFrame:
        card, layout = _make_card()
        layout.setSpacing(6)

        self._estimate_caption = _make_label("opFieldLabel")
        self._estimate_info = _make_label("opHint")
        self._estimate_headline = _make_label("opFileName")
        self._reach_label = _make_label("opHint")
        self._reach_advice = _make_label("opHint")
        self._estimate_note = _make_label("opHint")
        self._estimate_warning = _make_label("opWarning")

        for label in (
            self._estimate_caption,
            self._estimate_info,
            self._estimate_headline,
            self._reach_label,
            self._reach_advice,
            self._estimate_note,
            self._estimate_warning,
        ):
            layout.addWidget(label)

        return card

    def _build_options_card(self) -> QFrame:
        card, layout = _make_card()
        layout.setSpacing(14)

        level_field, self._level_caption, self._level_buttons = (
            self._make_segment(_PROFILES)
        )

        for button in self._level_buttons.values():
            button.clicked.connect(self._load_profile)

        self._level_hint = _make_label("opHint")
        self._level_warning = _make_label("opWarning")

        number_row = QHBoxLayout()
        number_row.setSpacing(12)

        self._min_dpi_input, self._min_dpi_caption, self._min_dpi_error = (
            self._add_number_field(number_row)
        )
        self._max_dpi_input, self._max_dpi_caption, self._max_dpi_error = (
            self._add_number_field(number_row)
        )
        self._quality_input, self._quality_caption, self._quality_error = (
            self._add_number_field(number_row)
        )

        color_field, self._color_caption, self._color_buttons = (
            self._make_segment(_COLOR_MODES)
        )

        for button in self._color_buttons.values():
            button.clicked.connect(self._on_color_mode_changed)

        self._color_buttons[ColorMode.ORIGINAL.value].setChecked(True)
        self._color_hint = _make_label("opHint")

        self._target_check = OptionCheckBox()
        self._target_check.toggled.connect(self._update_view)
        target_box = self._build_target_box()

        self._raster_check = OptionCheckBox()
        self._raster_check.toggled.connect(self._update_view)
        self._raster_warning = _make_label("opWarning")

        self._name_input = self._make_line_edit()
        self._name_input.textChanged.connect(self._update_view)
        name_field, self._name_caption = self._make_field(self._name_input)
        self._name_caption.setBuddy(self._name_input)

        layout.addWidget(level_field)
        layout.addWidget(self._level_hint)
        layout.addWidget(self._level_warning)
        layout.addLayout(number_row)
        layout.addWidget(color_field)
        layout.addWidget(self._color_hint)
        layout.addWidget(self._target_check)
        layout.addWidget(target_box)
        layout.addWidget(self._raster_check)
        layout.addWidget(self._raster_warning)
        layout.addWidget(name_field)

        return card

    def _add_number_field(
        self,
        row: QHBoxLayout,
    ) -> tuple[QLineEdit, QLabel, QLabel]:
        """Sayı alanı ve altında gerekçesi; (alan, başlık, gerekçe)."""
        edit = self._make_line_edit()

        locale = QLocale.c()
        locale.setNumberOptions(QLocale.NumberOption.RejectGroupSeparator)
        validator = QIntValidator(0, _NUMBER_INPUT_MAX, edit)
        validator.setLocale(locale)

        edit.setValidator(validator)
        edit.textEdited.connect(self._remember_custom_values)
        edit.textChanged.connect(self._update_view)

        container, caption = self._make_field(edit)
        caption.setBuddy(edit)

        error = _make_label("opWarning")
        container.layout().addWidget(error)

        row.addWidget(container, 1, Qt.AlignmentFlag.AlignTop)

        return edit, caption, error

    def _build_target_box(self) -> QWidget:
        self._target_box = QWidget()

        column = QVBoxLayout(self._target_box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)

        self._target_input = self._make_line_edit()
        self._target_input.setFixedWidth(_TARGET_INPUT_WIDTH)
        self._target_input.setValidator(
            QRegularExpressionValidator(
                QRegularExpression(_TARGET_PATTERN), self._target_input
            )
        )
        self._target_input.textChanged.connect(self._update_view)

        target_field, self._target_caption = self._make_field(
            self._target_input
        )
        self._target_caption.setBuddy(self._target_input)

        unit_field, self._unit_caption, self._unit_buttons = (
            self._make_segment(tuple(_UNIT_BYTES))
        )

        for unit, button in self._unit_buttons.items():
            button.setText(unit)
            button.setMinimumHeight(self._target_input.minimumHeight())
            button.clicked.connect(self._on_unit_changed)

        self._unit_buttons[self._unit].setChecked(True)

        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(target_field)
        row.addWidget(unit_field)
        row.addStretch(1)

        self._target_error = _make_label("opWarning")
        self._floor_hint = _make_label("opHint")
        self._quality_check = OptionCheckBox()
        self._quality_check.toggled.connect(self._update_view)

        column.addLayout(row)
        column.addWidget(self._target_error)
        column.addWidget(self._quality_check)
        column.addWidget(self._floor_hint)

        return self._target_box

    def _apply_tab_order(self) -> None:
        widgets = [
            *self._file_row.findChildren(QPushButton),
            *self._level_buttons.values(),
            *self._number_inputs(),
            *self._color_buttons.values(),
            self._target_check,
            self._target_input,
            *self._unit_buttons.values(),
            self._quality_check,
            self._raster_check,
            self._name_input,
            self._compress_button,
        ]

        for first, second in pairwise(widgets):
            QWidget.setTabOrder(first, second)

    # ------------------------------------------------------------------
    # Seçenekler
    # ------------------------------------------------------------------

    def _level(self) -> str:
        for key, button in self._level_buttons.items():
            if button.isChecked():
                return key

        return CompressionProfile.BALANCED.value

    def _color_mode(self) -> ColorMode:
        for key, button in self._color_buttons.items():
            if button.isChecked():
                return ColorMode(key)

        return ColorMode.ORIGINAL

    def _on_color_mode_changed(self) -> None:
        """Tahmin, rengi çevrilmiş kopyanın incelenmesine dayanır."""
        if self._color_mode() != self._analyzed_color_mode:
            self._restart_analysis()

        self._update_view()

    def apply_defaults(self) -> None:
        """Ayarlar'daki varsayılan sıkıştırma seviyesini uygular."""
        self._level_buttons[app_settings.default_compress_level()].setChecked(
            True
        )
        self._load_profile()

    def _number_inputs(self) -> tuple[QLineEdit, QLineEdit, QLineEdit]:
        return (self._min_dpi_input, self._max_dpi_input, self._quality_input)

    def _load_profile(self) -> None:
        """Hazır profil değerleri doldurup kilitler. Özel'de kullanıcının
        önceki değerleri, yoksa ekrandaki son profilinkiler kalır."""
        profile = CompressionProfile(self._level())
        custom = profile is CompressionProfile.CUSTOM

        if custom:
            values = self._custom_values
        else:
            preset = get_preset_options(profile)
            values = (preset.min_dpi, preset.max_dpi, preset.image_quality)

        for edit, value in zip(self._number_inputs(), values or ()):
            edit.setText(str(value))

        for edit in self._number_inputs():
            edit.setEnabled(custom)

        self._update_view()

    def _remember_custom_values(self) -> None:
        self._custom_values = tuple(
            edit.text() for edit in self._number_inputs()
        )

    def _on_unit_changed(self) -> None:
        unit = next(
            key
            for key, button in self._unit_buttons.items()
            if button.isChecked()
        )

        if unit == self._unit:
            return

        previous, self._unit = self._unit, unit
        value = _parse_decimal(self._target_input.text())

        if value is None:
            self._update_view()
            return

        converted = value * _UNIT_BYTES[previous] / _UNIT_BYTES[unit]
        text = f"{converted:.{_UNIT_DECIMALS[unit]}f}"
        self._target_input.setText(
            localize_number(text.rstrip("0").rstrip("."))
        )

    def _target_bytes(self) -> int | None:
        """Hedef istenmiyorsa veya alan geçersizse None."""
        value = _parse_decimal(self._target_input.text())

        if not self._target_check.isChecked() or value is None:
            return None

        return round(value * _UNIT_BYTES[self._unit]) or None

    def _can_lower_quality(self) -> bool:
        """Hedef için girilen kalitenin altına inmenin bir etkisi var mı."""
        quality = _parse_int(self._quality_input.text())

        return (
            self._target_check.isChecked()
            and self._level() == CompressionProfile.CUSTOM.value
            and quality is not None
            and quality > STRONG_QUALITY_FLOOR
        )

    def _options(self) -> PdfCompressionOptions | None:
        """Hedef dışındaki seçenekler; alanlardan biri geçersizse None."""
        values = [_parse_int(edit.text()) for edit in self._number_inputs()]

        if None in values:
            return None

        try:
            return PdfCompressionOptions(
                CompressionProfile(self._level()),
                *values,
                allow_raster_fallback=self._raster_check.isChecked(),
                color_mode=self._color_mode(),
                allow_quality_reduction=(
                    self._quality_check.isChecked()
                    and self._can_lower_quality()
                ),
            )
        except ValueError:
            return None

    def _compress_options(self) -> PdfCompressionOptions | None:
        options = self._options()

        if options is None or not self._target_check.isChecked():
            return options

        target = self._target_bytes()

        if target is None:
            return None

        return replace(options, target_size_bytes=target)

    def _can_compress(self) -> bool:
        return (
            bool(self._paths)
            and bool(self._name_input.text().strip())
            and not self._runner.is_running
            and self._analysis_error not in _BLOCKING_REASONS
            and self._compress_options() is not None
        )

    # ------------------------------------------------------------------
    # Görünüm
    # ------------------------------------------------------------------

    def _format_size_range(self, minimum: int, maximum: int) -> str:
        low = self._format_size(minimum)
        high = self._format_size(maximum)

        if low == high:
            return high

        number, unit = low.split()

        return f"{number if high.endswith(unit) else low}–{high}"

    def _format_percent(self, low: float, high: float) -> str:
        first, last = round(low), round(high)
        value = str(last) if first == last else f"{first}–{last}"

        return self._language_manager.tr("common.percent").format(value=value)

    def _update_view(self) -> None:
        # Alanlar kurulurken gelen sinyaller yok sayılır.
        if not hasattr(self, "_compress_button"):
            return

        tr = self._language_manager.tr
        level = self._level()

        self._level_hint.setText(tr(f"compress.level_hint.{level}"))
        self._color_hint.setText(
            tr(f"compress.color_hint.{self._color_mode().value}")
        )
        _set_optional_text(
            self._level_warning,
            tr("compress.strong_warning")
            if level == CompressionProfile.STRONG.value
            else "",
        )
        _set_optional_text(
            self._raster_warning,
            tr("compress.raster_warning")
            if self._raster_check.isChecked()
            else "",
        )
        self._update_field_errors()
        self._update_target_box()
        self._update_estimate()

        self._scroll.setEnabled(not self._runner.is_running)
        self._compress_button.setEnabled(self._can_compress())

    def _update_field_errors(self) -> None:
        tr = self._language_manager.tr
        min_dpi, max_dpi, quality = (
            _parse_int(edit.text()) for edit in self._number_inputs()
        )
        dpi_range = tr("compress.invalid_range").format(
            min=MIN_DPI, max=MAX_DPI
        )
        min_error = max_error = quality_error = ""

        if min_dpi is not None and not MIN_DPI <= min_dpi <= MAX_DPI:
            min_error = dpi_range
        elif None not in (min_dpi, max_dpi) and min_dpi > max_dpi:
            min_error = tr("compress.invalid_dpi_order")

        if max_dpi is not None and not MIN_DPI <= max_dpi <= MAX_DPI:
            max_error = dpi_range

        if quality is not None and not MIN_QUALITY <= quality <= MAX_QUALITY:
            quality_error = tr("compress.invalid_range").format(
                min=MIN_QUALITY, max=MAX_QUALITY
            )

        _set_optional_text(self._min_dpi_error, min_error)
        _set_optional_text(self._max_dpi_error, max_error)
        _set_optional_text(self._quality_error, quality_error)

    def _update_target_box(self) -> None:
        tr = self._language_manager.tr
        options = self._options()
        invalid = (
            bool(self._target_input.text()) and self._target_bytes() is None
        )
        floor_hint = ""

        if options is not None:
            floor_hint = tr("compress.quality_floor").format(
                floor=quality_floor(options)
            )

        self._target_box.setVisible(self._target_check.isChecked())
        self._quality_check.setVisible(self._can_lower_quality())
        _set_optional_text(
            self._target_error,
            tr("compress.invalid_target") if invalid else "",
        )
        _set_optional_text(self._floor_hint, floor_hint)

    def _update_estimate(self) -> None:
        tr = self._language_manager.tr
        info = headline = reach = advice = note = warning = ""

        if self._analysis_error is not None:
            headline = tr("compress.estimate.failed")

            if self._analysis_error in _BLOCKING_REASONS:
                warning = tr(f"op.error.{self._analysis_error}")

        elif self._analysis is None:
            headline = tr("compress.estimate.analyzing")

            if self._color_mode() != ColorMode.ORIGINAL:
                headline = tr("compress.estimate.converting")

        else:
            info = self._document_info()
            options = self._options()

            if options is None:
                headline = tr("compress.estimate.invalid")
            else:
                headline, reach, advice, note = self._forecast_texts(options)

            if self._is_analysis_complete():
                warning = " ".join(
                    self._kept_page_texts(self._analysis.conversion)
                )

        _set_optional_text(self._estimate_info, info)
        self._estimate_headline.setText(headline)
        _set_optional_text(self._reach_label, reach)
        _set_optional_text(self._reach_advice, advice)
        _set_optional_text(self._estimate_note, note)
        _set_optional_text(self._estimate_warning, warning)

    def _document_info(self) -> str:
        """Örnek sayfaların görsel sayısı belgeninki değildir; onun yerine
        varsa özgün renklerin incelemesi anlatılır."""
        analysis = self._analysis

        if not self._is_analysis_complete():
            analysis = self._full_analyses.get(ColorMode.ORIGINAL)

        if analysis is None:
            return ""

        tr = self._language_manager.tr
        info = tr("compress.estimate.info").format(
            size=self._format_size(analysis.original_size_bytes),
            pages=analysis.page_count,
            images=analysis.image_count,
        )

        if analysis.stencil_mask_count:
            info += tr("compress.estimate.masks").format(
                count=analysis.stencil_mask_count,
                size=self._format_size(analysis.stencil_mask_bytes),
            )

        return info

    def _forecast_texts(
        self,
        options: PdfCompressionOptions,
    ) -> tuple[str, str, str, str]:
        """(tahmin, hedefe ulaşılabilirlik, öneri, not). PDF yeniden taranmaz ve
        hesap birkaç ms sürdüğü için arayüz iş parçacığında yapılır."""
        tr = self._language_manager.tr
        options = replace(options, target_size_bytes=self._target_bytes())
        forecast = backend_gateway.forecast_compression(
            self._analysis, options
        )
        reachability = forecast.reachability

        if reachability is TargetReachability.ALREADY_MET:
            conversion = self._analysis.conversion
            key = "already_met"

            if conversion is not None and conversion.changed:
                key = "met_by_conversion"

            return tr(f"compress.estimate.reach.{key}"), "", "", ""

        estimate = forecast.estimate
        best = estimate.best_case_savings_percent

        if best < MIN_SAVINGS_RATIO * 100:
            headline = tr("compress.estimate.no_gain")
        else:
            headline = tr("compress.estimate.range").format(
                size=self._format_size_range(
                    estimate.estimated_min_size_bytes,
                    estimate.estimated_max_size_bytes,
                ),
                percent=self._format_percent(
                    estimate.worst_case_savings_percent, best
                ),
            )

        reach = ""

        if reachability is not None:
            key = reachability.value

            if (
                reachability is TargetReachability.UNLIKELY
                and options.allow_raster_fallback
            ):
                key = "unlikely_raster"

            reach = tr(f"compress.estimate.reach.{key}")

        note = tr(
            "compress.estimate.disclaimer_raster"
            if options.allow_raster_fallback
            else "compress.estimate.disclaimer"
        )

        if not self._is_analysis_complete():
            note = tr("compress.estimate.preliminary")

        return headline, reach, self._target_advice(options, forecast), note

    def _target_advice(
        self,
        options: PdfCompressionOptions,
        forecast: CompressionForecast,
    ) -> str:
        """Hedef kesin görünmüyorsa inilebilecek boyut ve hedefe
        yaklaştıracak seçenek. Hiçbir seçenek kendiliğinden açılmaz."""
        if forecast.smallest is None or forecast.reachability not in (
            TargetReachability.UNCERTAIN,
            TargetReachability.UNLIKELY,
        ):
            return ""

        tr = self._language_manager.tr
        advice = [
            tr("compress.estimate.smallest").format(
                size=self._format_size(
                    forecast.smallest.estimated_midpoint_bytes
                )
            )
        ]

        if self._can_lower_quality() and not options.allow_quality_reduction:
            lowered = backend_gateway.forecast_compression(
                self._analysis, replace(options, allow_quality_reduction=True)
            )
            key = "lower_quality"

            if lowered.reachability is TargetReachability.UNLIKELY:
                key = "lower_quality_insufficient"

            advice.append(
                tr(f"compress.estimate.{key}").format(
                    option=tr("compress.quality_check"),
                    size=self._format_size(
                        lowered.smallest.estimated_midpoint_bytes
                    ),
                )
            )

        return " ".join(advice)

    def _kept_page_texts(
        self,
        conversion: ColorConversionSummary | None,
    ) -> list[str]:
        """İstenen renge çevrilmeyen sayfaların açıklamaları."""
        if conversion is None:
            return []

        tr = self._language_manager.tr
        unchanged = not conversion.changed and not conversion.original_color_pages

        return [
            tr(f"compress.color_note.{key}").format(count=count)
            for key, count in (
                ("already", unchanged),
                ("original", conversion.original_color_pages),
                ("gray", conversion.gray_pages),
            )
            if count
        ]

    def _refresh_content(self) -> None:
        if self._file_row is not None:
            self._file_holder.removeWidget(self._file_row)
            self._file_row.deleteLater()
            self._file_row = None

        if self._paths:
            self._file_row = self._build_file_row(self._paths[0])
            self._file_holder.addWidget(self._file_row)
            self._apply_tab_order()

        self._update_view()

    def _retranslate_content(self) -> None:
        tr = self._language_manager.tr

        self._estimate_caption.setText(tr("compress.estimate.title"))
        self._level_caption.setText(tr("compress.level"))

        for key, button in self._level_buttons.items():
            button.setText(tr(f"compress.level.{key}"))

        self._color_caption.setText(tr("compress.color"))

        for key, button in self._color_buttons.items():
            button.setText(tr(f"compress.color.{key}"))

        for caption, editor, key in (
            (self._min_dpi_caption, self._min_dpi_input, "compress.min_dpi"),
            (self._max_dpi_caption, self._max_dpi_input, "compress.max_dpi"),
            (self._quality_caption, self._quality_input, "compress.quality"),
            (self._target_caption, self._target_input, "compress.target_size"),
            (self._name_caption, self._name_input, "compress.output_name"),
        ):
            caption.setText(tr(key))
            editor.setAccessibleName(tr(key))

        self._unit_caption.setText(tr("compress.unit"))
        self._target_check.setText(tr("compress.target_check"))
        self._quality_check.setText(tr("compress.quality_check"))
        self._raster_check.setText(tr("compress.raster_check"))
        self._compress_button.setText(tr("compress.action"))

        if self._paths and not self._name_input.isModified():
            self._set_default_name()

    def _set_default_name(self) -> None:
        suffix = self._language_manager.tr("compress.name_suffix")
        self._name_input.setText(f"{Path(self._paths[0]).stem}{suffix}")

    def _apply_content_theme(self) -> None:
        self._compress_button.setIcon(
            self._theme_manager.primary_icon("fa5s.compress-arrows-alt")
        )

    # ------------------------------------------------------------------
    # Analiz
    # ------------------------------------------------------------------

    def _on_files_changed(self) -> None:
        self._closing = False
        self._full_analyses.clear()
        self._quality_check.setChecked(False)
        self._raster_check.setChecked(False)
        self._color_buttons[ColorMode.ORIGINAL.value].setChecked(True)

        if self._paths:
            self._set_default_name()
        else:
            self._name_input.clear()
            self._target_check.setChecked(False)
            self._target_input.clear()
            self.apply_defaults()

        self._restart_analysis()

    def _is_analysis_complete(self) -> bool:
        return self._analysis is not None and self._analysis.page_sample is None

    def _restart_analysis(self) -> None:
        version = file_version(self._paths[0]) if self._paths else None

        if version is None or version != self._file_version:
            self._full_analyses.clear()

        self._file_version = version
        self._analyzed_color_mode = self._color_mode()
        self._quick_analysis_done = (
            self._analyzed_color_mode is ColorMode.ORIGINAL
        )
        self._analysis_id += 1
        self._analysis = self._full_analyses.get(self._analyzed_color_mode)
        self._analysis_error = None
        self._analysis_runner.cancel()
        self._resume_analysis()

    def _resume_analysis(self) -> None:
        """Seçili dosyanın tam sonucu yoksa analizi başlatır; renk
        çevrilecekse önce birkaç sayfalık ön incelemeyi. Süren eski iş
        bitince veya sıkıştırma durunca yeniden çağrılır."""
        if (
            self._closing
            or not self._paths
            or self._is_analysis_complete()
            or self._analysis_error is not None
            or self._runner.is_running
            or self._analysis_runner.is_running
        ):
            return

        path = self._paths[0]
        mode = self._analyzed_color_mode
        # Analiz renk modu dışındaki seçeneklerden bağımsızdır; tahmin
        # ekrandakilerle yeniden hesaplanır.
        options = replace(
            get_preset_options(CompressionProfile.BALANCED),
            color_mode=mode,
        )

        def quick_task(cancellation):
            return backend_gateway.quick_analyze_for_compression(
                path, mode, cancellation
            )

        def full_task(cancellation):
            return backend_gateway.analyze_for_compression(
                path, options, cancellation
            ).analysis

        task = full_task if self._quick_analysis_done else quick_task
        self._running_analysis_id = self._analysis_id
        self._analysis_runner.run(task, cancellable=True)

    def _on_analysis_succeeded(
        self,
        analysis: PdfAnalysisResult | None,
    ) -> None:
        if self._running_analysis_id != self._analysis_id:
            self._resume_analysis()
            return

        self._quick_analysis_done = True
        self._analysis = analysis

        if self._is_analysis_complete():
            self._full_analyses[self._analyzed_color_mode] = analysis
        else:
            self._resume_analysis()

        self._update_view()

    def _on_analysis_errored(self, error) -> None:
        if self._running_analysis_id != self._analysis_id:
            self._resume_analysis()
            return

        if not self._quick_analysis_done:
            # Gerekçeyi, ayrı bir yol izleyen tam inceleme bildirir.
            logger.warning("Ön inceleme yapılamadı: %s", type(error).__name__)
            self._quick_analysis_done = True
            self._resume_analysis()
            return

        if isinstance(error, OperationError):
            self._analysis_error = error.reason
        else:
            logger.error(
                "Analiz beklenmedik şekilde başarısız oldu: %s",
                type(error).__name__,
            )
            self._analysis_error = "unknown"

        self._update_view()

    # ------------------------------------------------------------------
    # Sıkıştırma ve sonuç
    # ------------------------------------------------------------------

    def _on_compress(self) -> None:
        if not self._can_compress():
            return

        path = self._paths[0]
        name = self._name_input.text().strip()
        options = self._compress_options()

        def task(report, cancellation):
            return backend_gateway.compress_pdf(
                path, name, options, report, cancellation
            )

        self._analysis_runner.cancel()
        self._run_task(
            task,
            self._language_manager.tr("compress.busy"),
            with_progress=True,
            cancellable=True,
        )

    def _on_cancelled(self) -> None:
        super()._on_cancelled()

        self._compress_button.setFocus()
        self._resume_analysis()

    def _on_errored(self, error) -> None:
        if self._closing:
            return

        super()._on_errored(error)

        # Hata dosyanın değiştiğini gösterebilir; tahmin yeniden üretilir.
        self._full_analyses.clear()
        self._restart_analysis()
        self._update_view()

    def _handle_result(self, result) -> None:
        if self._closing:
            return

        # Sonuç penceresinin arkasındaki alanlar kilitli kalmasın.
        self._update_view()

        tr = self._language_manager.tr
        outcome = result.outcome
        variant, icon_name = "info", "fa5s.info"

        if outcome.original_preserved:
            title = tr("compress.preserved_title")
            body = tr(
                f"compress.preserved.{outcome.original_preserved_reason.value}"
            )
        elif outcome.target_reached is False:
            title = tr("compress.target_missed_title")
            body = tr(
                "compress.target_missed_body"
                if outcome.saved_bytes
                else "compress.converted_body"
            )
            icon_name = "fa5s.exclamation"
        else:
            title = tr("compress.success_title")
            body = tr(
                "compress.success_body"
                if outcome.saved_bytes
                else "compress.converted_body"
            )
            variant, icon_name = "success", "fa5s.check"

        self._show_result(
            title=title,
            body=body,
            documents=[result.document],
            variant=variant,
            icon_name=icon_name,
            view_on_confirm=True,
            details=self._result_details(outcome),
        )

        self.clear_files()

    def _result_details(self, outcome) -> list[tuple[str, str]]:
        tr = self._language_manager.tr
        saved = tr("compress.result.saved_none")

        if outcome.saved_bytes:
            percent = self._format_percent(
                outcome.savings_percent, outcome.savings_percent
            )
            saved = f"{self._format_size(outcome.saved_bytes)} ({percent})"

        rows = [
            ("before", self._format_size(outcome.original_size_bytes)),
            ("after", self._format_size(outcome.output_size_bytes)),
            ("saved", saved),
            ("profile", tr(f"compress.level.{outcome.profile.value}")),
        ]

        if outcome.target_size_bytes is not None:
            target = self._format_size(outcome.target_size_bytes)

            if outcome.target_reached:
                value = tr("compress.result.target_reached").format(
                    target=target
                )
            else:
                # 1 KB altındaki aşım "0 KB" görünmesin.
                excess = max(outcome.target_excess_bytes, _UNIT_BYTES["KB"])
                value = tr("compress.result.target_exceeded").format(
                    target=target, excess=self._format_size(excess)
                )

            rows.append(("target", value))

        seconds = localize_number(f"{outcome.elapsed_seconds:.1f}")
        rows.append(
            ("duration", tr("compress.result.seconds").format(value=seconds))
        )

        if outcome.conversion is not None:
            mode = tr(f"compress.color.{outcome.conversion.mode.value}")
            notes = self._kept_page_texts(outcome.conversion)
            rows.append(("color", " · ".join([mode, *notes])))

        if outcome.rasterized:
            rows.append(("method", tr("compress.result.rasterized")))

        kept = outcome.skipped_image_count + outcome.unsupported_image_count

        if kept and not outcome.original_preserved:
            rows.append(("images", self._kept_images_text(outcome, kept)))

        return [(tr(f"compress.result.{key}"), value) for key, value in rows]

    def _kept_images_text(self, outcome, kept: int) -> str:
        tr = self._language_manager.tr
        text = tr("compress.result.images_kept").format(count=kept)
        within_limits = outcome.within_limits_image_count
        no_gain = outcome.no_gain_image_count

        if not within_limits and not no_gain:
            return text

        reasons = (
            ("within_limits", within_limits),
            ("no_gain", no_gain),
            ("unsafe", kept - within_limits - no_gain),
        )

        return "\n".join(
            [
                text,
                *(
                    tr(f"compress.result.images_{key}").format(count=count)
                    for key, count in reasons
                    if count
                ),
            ]
        )

    def shutdown(self) -> None:
        self._closing = True
        self._analysis_runner.cancel()
        self._runner.stop(SHUTDOWN_WAIT_MS)
        self._analysis_runner.stop(SHUTDOWN_WAIT_MS)
        self._resolver.clear()
