"""Bates Numaralandırma: bir veya birden çok PDF'e sıra numarası ekler."""

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.application.bates.options import BatesFormat, BatesOptions
from pdf_reme.application.bates.plan import DocumentNumbers, plan_numbers
from pdf_reme.application.bates.preview import (
    BatesPreviewRequest,
    BatesPreviewResult,
)
from pdf_reme.application.use_cases.number_pdfs import BatesSource
from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.components.bates_preview_panel import (
    BatesPreviewPanel,
)
from pdf_reme.presentation.components.bates_settings_panel import (
    BatesSettingsPanel,
)
from pdf_reme.presentation.components.before_after_view import build_pyramid
from pdf_reme.presentation.components.overlap_check import OverlapCheck
from pdf_reme.presentation.components.preview_session import PreviewSession
from pdf_reme.presentation.components.preview_split import PreviewSplit
from pdf_reme.presentation.pages.preview_tool_page import PreviewToolPage
from pdf_reme.presentation.widgets.app_dialog import AppDialog, DialogItem
from pdf_reme.presentation.widgets.elided_label import ElidedLabel
from pdf_reme.presentation.widgets.icon_button import (
    describe_button,
    icon_button,
)
from pdf_reme.presentation.widgets.reorderable_list import ReorderableRowList

# Satır yüksekliği ve satır arası boşluk.
_ROW_PITCH = 64
# Yarım satır, listenin kaydığını belli eder.
_MAX_VISIBLE_ROWS = 2.5
# Kısa pencerede yer önizlemeye kalır.
_SHORT_PAGE_HEIGHT = 780
_MAX_VISIBLE_ROWS_SHORT = 1.5
_SEPARATOR = "  •  "


def _file_version(path: str) -> tuple[int, int] | None:
    """Dosya değişince değişen değer; dosya okunamıyorsa None."""
    try:
        status = Path(path).stat()
    except OSError:
        return None

    return status.st_mtime_ns, status.st_size


def _single_layer(preview: BatesPreviewResult) -> tuple[tuple, tuple]:
    layers = build_pyramid(preview.image)

    return layers, layers


class BatesPage(PreviewToolPage):
    KEY = "bates"
    MULTIPLE = True
    ICON = "fa5s.sort-numeric-down"
    ACCENT = "orange"
    REJECTS_SIGNED = True

    def _init_state(self) -> None:
        super()._init_state()

        self._current: str | None = None
        self._auto_name = ""
        self._versions: dict[str, tuple[int, int] | None] = {}
        # Geçersiz ayarda boştur.
        self._numbers: dict[str, DocumentNumbers] = {}
        self._shown_preview: BatesPreviewResult | None = None
        self._overlap = OverlapCheck(self)

    def _create_session(self) -> PreviewSession:
        # Önizleme sınıfı çağrıda aranır; testler yerine sahtesini koyar.
        return PreviewSession(
            lambda path: backend_gateway.BatesPreview(path),
            _single_layer,
            self,
        )

    # ------------------------------------------------------------------
    # Yerleşim
    # ------------------------------------------------------------------

    def _build_content(self) -> QWidget:
        page = QWidget()

        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        self._preview = BatesPreviewPanel()
        self._settings = BatesSettingsPanel(
            self._make_segment, self._make_field, self._make_line_edit
        )
        self._split = PreviewSplit(
            self._preview, self._settings, self._build_documents_card()
        )

        layout.addWidget(self._split, 1)
        layout.addLayout(self._build_action_row())

        self._settings.changed.connect(self._on_settings_changed)
        self._settings.name_changed.connect(self._update_view)
        self._preview.document_selected.connect(self._select_document)
        self._overlap.changed.connect(self._show_overlap)
        self._connect_preview()

        return page

    def _build_documents_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("opCard")

        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 10, 12)
        layout.setSpacing(8)

        self._summary_label = ElidedLabel()
        self._summary_label.setObjectName("opFieldLabel")

        self._add_button = QPushButton()
        self._add_button.setObjectName("opSecondaryButton")
        self._add_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_button.clicked.connect(self._on_pick_file)
        self._add_library_button = icon_button(
            "fa5s.book", self._on_pick_library
        )
        self._clear_button = icon_button(
            "fa5s.trash-alt", self._on_clear
        )

        header = QHBoxLayout()
        header.setSpacing(6)
        header.addWidget(self._summary_label, 1)
        header.addWidget(self._add_button)
        header.addWidget(self._add_library_button)
        header.addWidget(self._clear_button)

        self._list = ReorderableRowList()
        self._list.reordered.connect(self._reorder_file)
        self._list.row_clicked.connect(self._select_document)

        self._list_scroll = QScrollArea()
        self._list_scroll.setObjectName("dashboardScrollArea")
        self._list_scroll.setWidgetResizable(True)
        self._list_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._list_scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._list_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._list_scroll.setWidget(self._list)

        layout.addLayout(header)
        layout.addWidget(self._list_scroll)

        return card

    def _refresh_content(self) -> None:
        count = len(self._paths)
        rows = []

        for index, path in enumerate(self._paths):
            row = self._build_file_row(
                path, index=index, count=count, movable=count > 1
            )
            row.setProperty("selected", count > 1 and path == self._current)
            rows.append(row)

        self._list.set_reorderable(count > 1)
        self._list.set_rows(rows)
        self._fit_list()
        self._show_numbers()

    def _fit_list(self) -> None:
        limit = (
            _MAX_VISIBLE_ROWS_SHORT
            if self.height() < _SHORT_PAGE_HEIGHT
            else _MAX_VISIBLE_ROWS
        )
        rows = min(max(len(self._paths), 1), limit)
        self._list_scroll.setFixedHeight(int(rows * _ROW_PITCH))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_list()

    def _retranslate_content(self) -> None:
        tr = self._language_manager.tr

        self._settings.retranslate_ui()
        self._add_button.setText(tr("tool.add_file"))

        for button, key in (
            (self._add_library_button, "tool.add_library"),
            (self._clear_button, "tool.clear"),
        ):
            describe_button(button, tr(key))

        self._refresh_default_name()
        super()._retranslate_content()

    def _apply_content_theme(self) -> None:
        super()._apply_content_theme()

        self._settings.apply_theme()

        for button, icon_name in (
            (self._add_button, "fa5s.plus"),
            (self._add_library_button, "fa5s.book"),
            (self._clear_button, "fa5s.trash-alt"),
        ):
            button.setIcon(self._theme_manager.control_icon(icon_name))

    # ------------------------------------------------------------------
    # Belgeler
    # ------------------------------------------------------------------

    def _on_files_changed(self) -> None:
        index = self._preview.document_index
        self._versions = {
            path: self._versions.get(path) or _file_version(path)
            for path in self._paths
        }
        self._update_page_limit()
        self._refresh_default_name()
        self._update_numbers()

        if self._current in self._paths:
            self._request_preview()
        elif self._paths:
            self._current = self._paths[min(index, len(self._paths) - 1)]
            self._open_preview(self._current)
        else:
            self._current = None
            self._open_preview(None)

    def _update_page_limit(self) -> None:
        self._settings.set_documents(
            len(self._paths),
            max((self._page_count_of(path) for path in self._paths), default=0),
        )

    def _page_count_of(self, path: str) -> int:
        return self._infos[path].page_count

    def _reread_changed_files(self) -> None:
        """Eklendikten sonra değişen belgelerin sayfaları yeniden sayılır."""
        changed = set()

        for path in self._paths:
            version = _file_version(path)

            if version is None or version == self._versions[path]:
                continue

            self._versions[path] = version

            try:
                info = backend_gateway.inspect_pdf(path)
            except backend_gateway.OperationError:
                # Nedenini numaralandırma bildirir.
                continue

            if not info.encrypted:
                self._infos[path] = replace(
                    info,
                    detached_signature=self._infos[path].detached_signature,
                )
                changed.add(path)

        if not changed:
            return

        self._update_page_limit()
        self._show_numbers()

        if self._current in changed:
            self._open_preview(self._current)
        else:
            self._request_preview()

    def _on_opened(self, page_count: int) -> None:
        if page_count != self._page_count_of(self._current):
            self._infos[self._current] = replace(
                self._infos[self._current], page_count=page_count
            )
            self._update_page_limit()
            self._show_numbers()

        super()._on_opened(page_count)

    def clear_files(self) -> None:
        # Süren denetim, silinecek çözülmüş kopyayı açık tutmasın.
        self._overlap.release()
        super().clear_files()

    def _refresh_default_name(self) -> None:
        """Kullanıcının yazdığı ad korunur."""
        name_input = self._settings.name_input

        if not self._paths:
            self._auto_name = ""
            name_input.clear()
        elif name_input.text() in ("", self._auto_name):
            self._auto_name = self._output_name(self._paths[0])
            name_input.setText(self._auto_name)

    def _output_name(self, path: str) -> str:
        suffix = self._language_manager.tr("bates.name_suffix")

        return f"{Path(path).stem}{suffix}"

    def _select_document(self, index: int) -> None:
        if self._runner.is_running or self._paths[index] == self._current:
            return

        self._current = self._paths[index]
        self._open_preview(self._current)
        self._refresh()
        self._list_scroll.ensureWidgetVisible(self._list.rows[index])

    def _move_file(self, index: int, offset: int) -> None:
        super()._move_file(index, offset)
        self._request_preview()

    def _reorder_file(self, source: int, slot: int) -> None:
        super()._reorder_file(source, slot)
        self._request_preview()

    # ------------------------------------------------------------------
    # Numaralar
    # ------------------------------------------------------------------

    def _on_settings_changed(self) -> None:
        self._show_numbers()
        self._request_preview()

    def _update_numbers(self) -> BatesOptions | None:
        options = self._settings.options()
        self._numbers = {}

        if options is not None:
            plan = plan_numbers(
                [self._page_count_of(path) for path in self._paths], options
            )
            self._numbers = dict(zip(self._paths, plan))

        return options

    def _show_numbers(self) -> None:
        """Özet, belge aralıkları, sayfanın numarası ve düğmeler."""
        options = self._update_numbers()
        tr = self._language_manager.tr
        count = len(self._paths)

        for index, (path, row) in enumerate(
            zip(self._paths, self._list.rows)
        ):
            pages = tr("document.meta.pages").format(
                count=self._page_count_of(path)
            )
            detail = pages + _SEPARATOR + self._range_text(options, path)
            row.findChild(QLabel, "opFileDetail").setText(
                f"{index + 1}.  {detail}" if count > 1 else detail
            )

        total = sum(len(item.values) for item in self._numbers.values())
        summary = [
            tr("bates.summary.documents").format(count=count),
            tr("bates.summary.pages").format(count=total),
        ]
        self._summary_label.setText(
            _SEPARATOR.join(summary if options else summary[:1])
        )

        if self._current:
            self._preview.set_document(
                self._paths.index(self._current),
                count,
                Path(self._current).name,
            )
            self._refresh_preview_texts()

        self._check_overlap(options)
        self._update_view()

    def _check_overlap(self, options: BatesOptions | None) -> None:
        # Numaralandırma sürerken denetlenmez; bitince yeniden başlar.
        if (
            options is None
            or self._runner.is_running
            or not any(item.values for item in self._numbers.values())
        ):
            self._overlap.stop()
        else:
            self._overlap.request(list(self._numbers.items()), options)

    def _show_overlap(self) -> None:
        self._settings.set_overlap(
            self._overlap.report, checking=self._overlap.is_checking
        )

    def _range_text(self, options: BatesOptions | None, path: str) -> str:
        tr = self._language_manager.tr

        if options is None:
            return tr("bates.range.invalid")

        numbers = self._numbers[path]

        if not numbers.values:
            return tr("bates.range.none")

        first, last = (
            options.format.text(number)
            for number in (numbers.first, numbers.last)
        )

        return first if first == last else f"{first} – {last}"

    # ------------------------------------------------------------------
    # Önizleme
    # ------------------------------------------------------------------

    def _preview_path(self) -> str | None:
        return self._current

    def _current_number(self) -> int | None:
        numbers = self._numbers.get(self._current)

        return numbers.values.get(self._page) if numbers else None

    def _preview_options(self) -> BatesPreviewRequest:
        options = self._settings.options()

        return BatesPreviewRequest(
            self._current_number(),
            options.format if options else BatesFormat(),
            self._settings.style_options(),
        )

    def _status_text(self) -> str:
        tr = self._language_manager.tr
        options = self._settings.options()
        number = self._current_number()

        if options is None:
            return tr("bates.status.invalid")

        if number is None:
            return tr("bates.status.unnumbered")

        status = tr("bates.status.number").format(
            number=options.format.text(number)
        )
        preview = self._shown_preview

        if self._shown_page != self._page or preview is None:
            return status

        if preview.overlaps:
            status += _SEPARATOR + tr("bates.status.overlaps")
        elif preview.position not in (None, options.style.position):
            status += _SEPARATOR + tr("bates.status.moved").format(
                position=tr(f"bates.position.{preview.position.value}")
            )

        return status

    def _on_preview_shown(self, preview: BatesPreviewResult) -> None:
        self._shown_preview = preview

    def hideEvent(self, event) -> None:
        super().hideEvent(event)

        if self._is_suspended:
            self._overlap.stop()

    def showEvent(self, event) -> None:
        was_suspended = self._is_suspended
        super().showEvent(event)

        if was_suspended:
            self._check_overlap(self._settings.options())

    def shutdown(self) -> None:
        self._overlap.shutdown()
        super().shutdown()

    # ------------------------------------------------------------------
    # Durum
    # ------------------------------------------------------------------

    def _update_view(self) -> None:
        # Alanlar kurulurken gelen sinyaller yok sayılır.
        if not hasattr(self, "_run_button"):
            return

        idle = bool(self._paths) and not self._runner.is_running
        single = len(self._paths) == 1

        self._run_button.setEnabled(
            idle
            and any(item.values for item in self._numbers.values())
            and not (
                single
                and (
                    self._blocked
                    or not self._settings.name_input.text().strip()
                )
            )
        )
        self._reset_button.setEnabled(idle)
        # İş sürerken klavyeyle de değiştirilemez.
        self._split.setEnabled(not self._runner.is_running)
        self._preview.set_outside_selection(
            bool(self._numbers) and self._current_number() is None
        )

    def _on_reset(self) -> None:
        self._settings.reset()

    # ------------------------------------------------------------------
    # Numaralandırma ve sonuç
    # ------------------------------------------------------------------

    def _on_run(self) -> None:
        if not self._run_button.isEnabled():
            return

        shown = self._numbers
        self._reread_changed_files()

        if self._numbers != shown:
            tr = self._language_manager.tr
            AppDialog.inform(
                self,
                title=tr("bates.changed_title"),
                body=tr("bates.changed_body"),
                variant="info",
                icon_name="fa5s.exclamation",
            )
            return

        options = self._settings.options()
        names = [self._output_name(path) for path in self._paths]

        if len(names) == 1:
            names = [self._settings.name_input.text().strip()]

        sources = [
            BatesSource(path, name, self._page_count_of(path))
            for path, name in zip(self._paths, names)
        ]

        self._start_task(
            lambda report, cancellation: backend_gateway.number_pdfs(
                sources, options, report, cancellation
            )
        )

    def _handle_result(self, result: backend_gateway.BatesResult) -> None:
        if self._closing:
            return

        # Sonuç penceresinin arkasındaki alanlar kilitli kalmasın.
        self._refresh()

        tr = self._language_manager.tr
        problems = self._problem_items(result)

        if not result.numbered:
            AppDialog.inform(
                self,
                title=tr("bates.error_title"),
                body=tr("bates.all_failed"),
                variant="danger",
                icon_name="fa5s.exclamation",
                items=problems,
            )
            self._session.resume()
            return

        if result.failed:
            kind = "partial"
        elif result.skipped:
            kind = "skipped"
        else:
            kind = "success"

        partial = bool(result.failed)
        self._show_result(
            title=tr(f"bates.{'partial' if partial else 'success'}_title"),
            variant="info" if partial else "success",
            icon_name="fa5s.exclamation" if partial else "fa5s.check",
            body=tr(f"bates.{kind}_body"),
            documents=[item.document for item in result.numbered],
            view_on_confirm=True,
            details=self._result_details(result),
            extra_items=problems,
        )

        self.clear_files()
        self._session.resume()

    def _problem_items(
        self,
        result: backend_gateway.BatesResult,
    ) -> list[DialogItem]:
        failed = [
            DialogItem(
                Path(failure.path).name,
                self._error_text(failure.reason),
                "fa5s.exclamation-circle",
                "red",
            )
            for failure in result.failed
        ]
        skipped = [
            DialogItem(
                Path(path).name,
                self._language_manager.tr("bates.range.none"),
                "fa5s.minus-circle",
                "orange",
            )
            for path in result.skipped
        ]

        return failed + skipped

    def _result_details(
        self,
        result: backend_gateway.BatesResult,
    ) -> list[tuple[str, str]]:
        outcomes = [item.outcome for item in result.numbered]
        rows = [
            ("pages", str(sum(item.numbered_count for item in outcomes))),
        ]
        moved = sum(item.moved_count for item in outcomes)

        if moved:
            rows.append(("moved", str(moved)))

        # Başa dönen numaralarda ortak bir aralık yoktur.
        if len(outcomes) == 1 or not self._settings.restarts:
            rows += [
                ("first", outcomes[0].first_text),
                ("last", outcomes[-1].last_text),
            ]

        rows += [
            (
                key,
                self._format_size(sum(getattr(o, field) for o in outcomes)),
            )
            for key, field in (
                ("before", "original_size_bytes"),
                ("after", "output_size_bytes"),
            )
        ]

        return [
            (self._language_manager.tr(f"bates.result.{key}"), value)
            for key, value in rows
        ]
