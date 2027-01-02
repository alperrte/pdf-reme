"""Açık bir belgenin çalışma alanı: araçlar, sayfalar, tuval ve paneller.

Her belgenin kendi çalışma alanı vardır; başka belge açılınca yenisi kurulur.
Belge yalnızca oturumun iş parçacığında değişir, burada son hali gösterilir."""

import textwrap
from collections import deque
from collections.abc import Callable, Iterable
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QMimeData,
    QPoint,
    QSignalBlocker,
    Qt,
    Signal,
)
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QHBoxLayout,
    QLineEdit,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.application.compression.cancellation import (
    CompressionCancelled,
)
from pdf_reme.application.editing.images import ExportLoss
from pdf_reme.application.editing.pages import HistoryStep, PageId, PageKind
from pdf_reme.application.editing.session import (
    AnalyzedPage,
    CancelCheck,
    EditingSession,
)
from pdf_reme.domain.document.geometry import Point
from pdf_reme.domain.document.page_content import ContentIssueKind
from pdf_reme.domain.document.selection import TextSelection
from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.editor import clipboard
from pdf_reme.presentation.editor.content_menus import (
    fill_image_menu,
    fill_text_menu,
)
from pdf_reme.presentation.editor.controls import (
    Action,
    announce,
    new_menu,
    tr,
)
from pdf_reme.presentation.editor.document_search import (
    DocumentSearch,
    Match,
)
from pdf_reme.presentation.editor.document_state import (
    DocumentState,
    read_state,
)
from pdf_reme.presentation.editor.image_drafts import DraftMode
from pdf_reme.presentation.editor.image_editing import ImageEditing
from pdf_reme.presentation.editor.image_panel import ImagePanel
from pdf_reme.presentation.editor.messages import explain, explain_image
from pdf_reme.presentation.editor.notice import Notice
from pdf_reme.presentation.editor.page_images import PageImages
from pdf_reme.presentation.editor.page_list import PageModel
from pdf_reme.presentation.editor.page_panels import (
    PageActions,
    PageGrid,
    PagePanel,
    PageStrip,
    fill_page_menu,
)
from pdf_reme.presentation.editor.page_requests import PageRequests
from pdf_reme.presentation.editor.page_view import PageView, Tool
from pdf_reme.presentation.editor.save_popover import SavePopover
from pdf_reme.presentation.editor.search_bar import SearchBar, SearchResults
from pdf_reme.presentation.editor.session_worker import (
    Job,
    SessionWorker,
    Work,
)
from pdf_reme.presentation.editor.shortcuts import Command, keys_of
from pdf_reme.presentation.editor.shortcuts_window import ShortcutsWindow
from pdf_reme.presentation.editor.status_bar import StatusBar
from pdf_reme.presentation.editor.text_editing import TextEditing
from pdf_reme.presentation.editor.text_panel import TextPanel, panel_width
from pdf_reme.presentation.editor.toolbar import Toolbar
from pdf_reme.presentation.stylesheet import scaled_text

_ZOOM_STEP = 1.15
# Açılışta sayfa, sağ panele yer bırakacak kadar büyük gösterilir.
_OPENING_ZOOM = 0.7, 1.25
_OPENING_MARGIN = 58
_POINT_PIXELS = 96 / 72
# Aranacak metin olarak alınan en uzun seçim.
_LONGEST_QUERY = 200
# Ekran okuyucuya söylenen seçim.
_LONGEST_TOLD = 200
# Bundan dar pencerede yan panel açıkken sayfa şeridi daralır.
_ROOMY = 1180

_HINTS = {
    Tool.EDIT: "edit.hint.edit",
    Tool.ADD: "edit.hint.add",
    Tool.IMAGE: "edit.hint.place_image",
}
_IMAGE_HINTS = {
    DraftMode.SELECTED: "edit.hint.image",
    DraftMode.CROP: "edit.hint.crop",
    DraftMode.REPLACE: "edit.hint.typing",
    DraftMode.INSERT: "edit.hint.typing",
}


class EditorWorkspace(QWidget):
    main_menu_requested = Signal()
    open_requested = Signal()
    library_requested = Signal()
    close_requested = Signal()
    # Eklenecek sayfaları kullanıcıya EditPage sordurur.
    insert_requested = Signal()
    document_open_requested = Signal(str)

    def __init__(
        self,
        worker: SessionWorker,
        state: DocumentState,
        name: str,
        parent: QWidget,
    ) -> None:
        super().__init__(parent)

        self._worker = worker
        self._state = state
        self._name = name
        # Kullanıcının son kaydettiği ad.
        self._save_name: str | None = None
        self._after_save: Action | None = None
        self._job: Job | None = None
        self._told_place = ""
        # Süren işin bitmesini bekleyen komutlar, istendikleri sırayla.
        self._waiting: deque[Action] = deque()
        self._is_managing = False
        self._is_panel_closed = False
        self._lists_results = False
        self._folds_itself = False
        self._is_opening_zoom_set = False

        self._images = PageImages(self)
        self._sources = PageRequests(
            worker,
            "sources",
            lambda session, page_id, _check: session.render_source(page_id),
            self,
        )
        self.search = DocumentSearch(worker, state, self)
        self._texts = PageRequests(worker, "analyze", self._read_page, self)
        self._images.failed.connect(self._sources.forget)

        actions = PageActions(
            rotate=self.rotate,
            nudge=self.nudge,
            move_to=self.move_to,
            duplicate=self.duplicate,
            delete=self.delete_pages,
            add_blank=self.add_blank,
            add_from_pdf=self.insert_requested.emit,
        )
        self._actions = actions
        self._model = PageModel(self)
        self.toolbar = Toolbar()
        self.strip = PageStrip(self._model, actions)
        self.grid = PageGrid(self._model)
        self.view = PageView()
        self.text_panel = TextPanel()
        self.image_panel = ImagePanel()
        self.page_panel = PagePanel(actions)
        self.search_bar = SearchBar(self.search, state)
        self.results = SearchResults(self.search)
        self.status = StatusBar()
        self._center = QStackedWidget()
        self._center.addWidget(self.view)
        self._center.addWidget(self.grid)
        # Şerit ve ızgara aynı seçimi gösterir.
        self.grid.pages.setSelectionModel(self.strip.pages.selectionModel())
        self._lay_out()
        self.notice = Notice(self._center)
        self.popover = SavePopover(self)
        self.text = TextEditing(
            worker,
            self.view,
            self.text_panel,
            self._images,
            self._submit_change,
            self,
        )
        self.images = ImageEditing(
            worker,
            self.view,
            self.image_panel,
            self._images,
            self._submit_change,
            self,
        )

        for pages in (self.strip.pages, self.grid.pages):
            pages.attach(self._images, self._sources)
            pages.pages_dropped.connect(self._drop_pages)
            pages.page_opened.connect(self._open_page)
            pages.delete_requested.connect(self.delete_pages)
            pages.menu_requested.connect(self._show_page_menu)

        self.view.attach(self._images, self._sources, self._texts)
        self.view.attach_search(self.search)
        self._connect()
        self._add_shortcuts()

        self.toolbar.show_document(name)
        self._show_state(state)
        self._select_pages([state.order[0]])
        self._show_tool()
        self.refresh()

        if state.text_restriction is not None:
            self.toolbar.allow_content(False)

    def _lay_out(self) -> None:
        center = QVBoxLayout()
        center.setSpacing(0)
        center.addWidget(self.search_bar)
        center.addWidget(self._center, 1)
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self.strip)
        body.addLayout(center, 1)
        self.search_bar.hide()

        for panel in (
            self.results,
            self.text_panel,
            self.image_panel,
            self.page_panel,
        ):
            body.addWidget(panel)
            panel.hide()

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.toolbar)
        column.addLayout(body, 1)
        column.addWidget(self.status)

    def _connect(self) -> None:
        bar = self.toolbar
        bar.main_menu_requested.connect(self.main_menu_requested)
        bar.open_requested.connect(self.open_requested)
        bar.library_requested.connect(self.library_requested)
        bar.close_requested.connect(self.close_requested)
        bar.undo_requested.connect(self.undo)
        bar.redo_requested.connect(self.redo)
        bar.tool_chosen.connect(self.choose_tool)
        bar.pages_requested.connect(
            lambda: self.manage_pages(not self._is_managing)
        )
        bar.zoom_stepped.connect(self._step_zoom)
        bar.zoom_chosen.connect(self.view.set_zoom)
        bar.fit_page_requested.connect(self.view.fit_page)
        bar.fit_width_requested.connect(self.view.fit_width)
        bar.save_requested.connect(self.save)
        bar.search_requested.connect(self._toggle_search)
        bar.help_requested.connect(self.show_shortcuts)
        self.search_bar.close_requested.connect(self.close_search)
        self.search_bar.list_toggled.connect(self._list_results)
        self.results.close_requested.connect(
            lambda: self._list_results(False)
        )

        self.view.zoom_changed.connect(self._show_zoom)
        self.view.current_page_changed.connect(self._on_page_changed)
        self.view.menu_requested.connect(self._show_content_menu)
        self._model_selection.selectionChanged.connect(
            self._on_pages_selected
        )
        self._texts.ready.connect(self._show_hint)

        for editing in (self.text, self.images):
            editing.changed.connect(self._show_content)
            editing.attention_needed.connect(self._open_panel)
            # Uygulanamayan taslağın arkasından istenenler de yapılmaz.
            editing.attention_needed.connect(self._waiting.clear)
            editing.finish_dropped.connect(self._waiting.clear)

        self.images.tool_requested.connect(self._set_tool)
        self.images.failed.connect(self._show_image_error)
        self.images.exported.connect(self._show_exported)
        self.images.copy_failed.connect(self._warn)
        self.images.copy_failed.connect(self._waiting.clear)
        self.view.input.paste_reduced.connect(self._warn)
        self.view.drag_finished.connect(self._show_selection)
        self.text_panel.close_requested.connect(self._close_panel)
        self.image_panel.close_requested.connect(self._close_panel)
        self.page_panel.close_requested.connect(self._close_panel)
        self.status.page_requested.connect(self._open_page)
        self.status.cancel_requested.connect(self._cancel_job)
        self.popover.save_requested.connect(self._save_as)
        self._worker.busy_changed.connect(self._on_busy)

    def _add_shortcuts(self) -> None:
        """Öbür kısayollar yalnızca odaktaki tuvalde veya listede geçerlidir."""
        for command, action in {
            Command.OPEN: self.open_requested.emit,
            Command.SAVE: self.save,
            Command.SAVE_AS: self.save,
            Command.HELP: self.show_shortcuts,
            Command.UNDO: self.undo,
            Command.REDO: self.redo,
            Command.COPY: self.copy,
            Command.CUT: self.cut,
            Command.PASTE: self.paste,
            Command.DUPLICATE: self.duplicate_image,
            Command.SELECT_ALL: self.select_all,
            Command.FIND: self.find,
            Command.FIND_NEXT: lambda: self._find_step(1),
            Command.FIND_PREVIOUS: lambda: self._find_step(-1),
            Command.ZOOM_IN: lambda: self._step_zoom(1),
            Command.ZOOM_OUT: lambda: self._step_zoom(-1),
            Command.FIT_PAGE: self.view.fit_page,
            Command.PREVIOUS_PAGE: lambda: self._turn_page(-1),
            Command.NEXT_PAGE: lambda: self._turn_page(1),
            Command.ESCAPE: self._escape,
        }.items():
            for keys in keys_of(command):
                QShortcut(
                    QKeySequence(keys),
                    self,
                    action,
                    context=Qt.ShortcutContext.WidgetWithChildrenShortcut,
                )

    def _read_page(
        self, session: EditingSession, page_id: PageId, check: CancelCheck
    ) -> AnalyzedPage:
        page = session.page(page_id, check_cancelled=check)

        if self.search.is_open:
            # İşaretler çizilirken arayüzü bekletmesin.
            _ = page.layout.search_text

        return page

    @property
    def _model_selection(self) -> object:
        return self.strip.pages.selectionModel()

    # ------------------------------------------------------------------
    # EditPage için

    @property
    def state(self) -> DocumentState:
        return self._state

    @property
    def is_busy(self) -> bool:
        return self._worker.is_busy

    @property
    def has_unsaved_changes(self) -> bool:
        return (
            self._state.has_unsaved_changes
            or self.text.has_changes
            or self.images.has_changes
            or self.image_panel.has_typed
        )

    def close_document(self) -> None:
        """Dosyaları bırakır; süren iş iptal edilir."""
        self._images.clear()
        self._worker.close()

    def refresh(self) -> None:
        """Dil, tema veya yazı boyutu değişince."""
        for part in (
            self.toolbar,
            self.strip,
            self.grid,
            self.search_bar,
            self.results,
            self.text_panel,
            self.image_panel,
            self.page_panel,
            self.status,
            self.popover,
        ):
            part.refresh()

        # Geçici haber eski dilde kalmasın.
        self.notice.hide()
        self.view.setAccessibleName(tr("edit.canvas.name"))
        self.view.input.setAccessibleName(tr("edit.canvas.text"))
        self.view.viewport().update()
        self._show_state_texts()
        self._show_content()
        self._show_zoom()

    # ------------------------------------------------------------------
    # Belgeyi değiştirme

    def _run(self, action: Action) -> None:
        """Komut, süren iş ve yarım kalmış düzenleme bittikten sonra
        çalışır. Hangi sayfalara uygulanacağı istendiği anda belirlenir,
        yerleri çalışırken bulunur."""
        self._waiting.append(action)
        self._run_next()

    def _run_next(self) -> None:
        if self._waiting and not self.is_busy:
            self._finish(self._start_next)

    def _start_next(self) -> None:
        if self._waiting:
            self._waiting.popleft()()
            self._run_next()

    def _finish(self, then: Action) -> None:
        """Yazılmakta olan metni ve yeri değişen görseli uygular."""
        self.text.finish(lambda: self.images.finish(then))

    def _switch(self, action: Action) -> None:
        """Belgeyi değiştirmeyen komut, uygulanacak bir şey yoksa süren işi
        beklemez."""
        is_editing = self.text.is_drafting or self.images.has_selection

        if self._waiting or (self.is_busy and is_editing):
            self._run(action)
        else:
            self._finish(action)

    def _change(
        self,
        work: Work,
        done: Callable[[object], object] = lambda _: None,
    ) -> None:
        self._submit_change(work, done, self._show_error)

    def _submit_change(
        self,
        work: Work,
        done: Callable[[object], object],
        failed: Callable[[Exception], object],
        busy_key: str = "edit.status.working",
    ) -> None:
        previous = self._state

        def changing(session, check_cancelled) -> object:
            result = work(session, check_cancelled)

            return result, read_state(session, previous)

        def on_done(answer: tuple[object, DocumentState]) -> None:
            result, state = answer
            self._show_state(state)
            self._restart_reading()
            done(result)
            self._run_next()

        def on_error(error: Exception) -> None:
            self._restart_reading()
            has_waiting = bool(self._waiting)
            self._waiting.clear()
            failed(error)

            if has_waiting:
                reason = (
                    explain_image
                    if self.images.has_selection
                    else explain
                )(error)
                self.notice.show_text(
                    f"{reason} {tr('edit.notice.skipped')}", is_warning=True
                )

        self.view.lock()
        self.status.start_busy(busy_key)
        self._job = self._worker.submit(changing, on_done, on_error)

    def _restart_reading(self) -> None:
        self._sources.restart()
        self._texts.restart()

    def _on_busy(self, is_busy: bool) -> None:
        if not is_busy:
            self._job = None
            self.view.is_locked = False
            self.status.stop_busy()

        self._show_save()

    def _cancel_job(self) -> None:
        if self._job is not None:
            self._job.cancellation.cancel()

    def _show_error(
        self,
        error: Exception,
        explain: Callable[[Exception], str] = explain,
    ) -> None:
        self.notice.show_text(
            explain(error),
            is_warning=not isinstance(error, CompressionCancelled),
        )

    def _show_image_error(self, error: Exception) -> None:
        self._show_error(error, explain_image)

    # ------------------------------------------------------------------
    # Sayfa işlemleri

    def _picked(self) -> list[PageId]:
        """Seçili sayfalar, yoksa bulunulan sayfa."""
        rows = self.strip.pages.selected_rows() or [
            self.view.current_position
        ]

        return [self._state.order[row] for row in rows]

    def _change_pages(
        self,
        pages: list[PageId],
        work: Callable[[EditingSession, list[PageId]], object],
        done: Callable[[object], object] = lambda _: None,
    ) -> None:
        """Beklerken silinen sayfalar atlanır."""

        def start() -> None:
            left = [page for page in pages if page in self._state.pages]

            if left:
                self._change(lambda session, _: work(session, left), done)

        self._run(start)

    def _position_after(self, page: PageId) -> int:
        """Sayfanın arkası; sayfa artık yoksa belgenin sonu."""
        order = self._state.order

        return order.index(page) + 1 if page in order else len(order)

    def rotate(self, degrees: int) -> None:
        self._change_pages(
            self._picked(),
            lambda session, pages: session.rotate_pages(pages, degrees),
        )

    def duplicate(self) -> None:
        self._change_pages(
            self._picked(),
            lambda session, pages: session.duplicate_pages(pages),
            self._go_to_pages,
        )

    def add_blank(self) -> None:
        last = self._picked()[-1]

        def start() -> None:
            position = self._position_after(last)
            self._change(
                lambda session, _: (session.insert_blank_page(position),),
                self._go_to_pages,
            )

        self._run(start)

    def insert_pages(
        self,
        source: Path,
        indexes: Iterable[int],
        position: int,
        inserted: Action = lambda: None,
    ) -> None:
        """`inserted`, yalnızca sayfalar gerçekten eklenince çağrılır."""
        before = self._state.order[position - 1] if position else None

        def done(pages: Iterable[PageId]) -> None:
            self._go_to_pages(pages)
            inserted()

        def start() -> None:
            target = 0 if before is None else self._position_after(before)
            self._change(
                lambda session, check: session.insert_pages(
                    source, indexes, target, check_cancelled=check
                ),
                done,
            )

        self._run(start)

    @property
    def last_picked(self) -> int:
        """Eklenen sayfaların varsayılan yeri; birden başlayan sıra."""
        return self._position_after(self._picked()[-1])

    def delete_pages(self) -> None:
        pages = self._picked()
        self._run(lambda: self._delete(pages))

    def _delete(self, pages: list[PageId]) -> None:
        pages = [page for page in pages if page in self._state.pages]

        if not pages:
            return

        if len(pages) == self._state.page_count:
            self.notice.show_text(
                tr("edit.page_error.all_pages"), is_warning=True
            )
            return

        first = self._state.order.index(pages[0])

        def done(_result: object) -> None:
            position = min(first, self._state.page_count - 1)
            self._go_to_pages([self._state.order[position]])
            self.notice.show_text(
                tr("edit.notice.deleted_one")
                if len(pages) == 1
                else tr("edit.notice.deleted_many", count=len(pages)),
                [("edit.undo", self.undo)],
            )

        self._change(lambda session, _: session.delete_pages(pages), done)

    def nudge(self, step: int) -> None:
        """Seçili sayfaları grup halinde bir sıra kaydırır."""
        self._move(self._picked(), lambda rows, _rest: rows[0] + step)

    def move_to(self, position: int) -> None:
        """Seçili sayfaların ilki `position`. sıraya gelir."""
        self._move(self._picked(), lambda _rows, _rest: position)

    def _drop_pages(self, row: int) -> None:
        rows = self.strip.pages.selected_rows()
        order = self._state.order
        # Önüne bırakılan, taşınmayan ilk sayfa.
        target = next(
            (
                order[after]
                for after in range(row, len(order))
                if after not in rows
            ),
            None,
        )

        if rows:
            self._move(
                [order[picked] for picked in rows],
                lambda _rows, rest: (
                    rest.index(target) if target in rest else len(rest)
                ),
            )

    def _move(
        self,
        pages: list[PageId],
        find: Callable[[list[int], list[PageId]], int],
    ) -> None:
        """`find`, sayfaların sıralarından ve geriye kalan sayfalardan yeni
        yeri bulur."""

        def start() -> None:
            order = self._state.order
            rows = [row for row, page in enumerate(order) if page in pages]

            if not rows:
                return

            moved = [order[row] for row in rows]
            rest = [page for page in order if page not in moved]
            position = max(0, min(len(rest), find(rows, rest)))
            self._change(
                lambda session, _: session.move_pages(moved, position),
                lambda _: self._go_to_pages(moved),
            )

        self._run(start)

    def _go_to_pages(self, page_ids: Iterable[PageId]) -> None:
        page_ids = list(page_ids)
        self._select_pages(page_ids)
        self._show_position(self._state.order.index(page_ids[0]))

    def _select_pages(self, page_ids: Iterable[PageId]) -> None:
        rows = {page_id: row for row, page_id in enumerate(self._state.order)}
        self.strip.pages.select_rows(
            rows[page_id] for page_id in page_ids if page_id in rows
        )

    # ------------------------------------------------------------------
    # Geçmiş

    def undo(self) -> None:
        if self.view.abort_drag():
            return

        if self.is_busy:
            self._run(self._undo)
        elif self.text.is_drafting:
            # Yazarken geri alma önce yazılan metindedir.
            if self.view.input.document().isUndoAvailable():
                self.view.input.undo()
            else:
                self.text.cancel()
        elif self.images.is_drafting:
            self.images.cancel()
        elif (
            self._state.can_undo
            or self.images.has_changes
            or self.images.is_choosing
        ):
            self._run(self._undo)

    def redo(self) -> None:
        if self.text.is_drafting and not self.is_busy:
            self.view.input.redo()
        elif self._state.can_redo or self.is_busy:
            self._run(self._redo)

    def _undo(self) -> None:
        if self._state.can_undo:
            self._change(lambda session, _: session.undo(), self._show_step)

    def _redo(self) -> None:
        if self._state.can_redo:
            self._change(lambda session, _: session.redo(), self._show_step)

    def _show_step(self, step: HistoryStep | None) -> None:
        """Değişen sayfa görünmüyorsa ona gidilir."""
        if step is None:
            return

        pages = [page for page in step.pages if page in self._state.pages]

        if pages and self._current_page not in pages:
            self._go_to_pages(pages)
        elif step.order_changed:
            # Adım sayfaları kaldırdıysa yerlerine gelen seçilir.
            self._select_pages(pages or [self._current_page])

    # ------------------------------------------------------------------
    # Araçlar ve görünüm

    def choose_tool(self, tool: Tool) -> None:
        self._switch(
            self.images.pick_new
            if tool is Tool.IMAGE
            else lambda: self._set_tool(tool)
        )
        # Taslak uygulanamadıysa araç değişmez; düğme eski yerine döner.
        self._show_tool()

    def _set_tool(self, tool: Tool) -> None:
        if tool is not Tool.IMAGE:
            self.images.forget_carried()

        self.view.set_tool(tool)
        self.manage_pages(False)
        self._show_tool()
        self.view.setFocus()

    def manage_pages(
        self, is_managing: bool, then: Action = lambda: None
    ) -> None:
        if is_managing == self._is_managing:
            then()
            return

        def switch() -> None:
            self._is_managing = is_managing
            self._is_panel_closed = False
            self._center.setCurrentWidget(
                self.grid if is_managing else self.view
            )
            self._show_tool()

            # Şerit ile sayfa paneli bir anlığına da yan yana durmaz.
            if is_managing:
                self.strip.hide()
                self._show_panels()
            else:
                self._show_panels()
                self.strip.show()

            if is_managing:
                self.grid.pages.setFocus()
                self.grid.pages.scrollTo(
                    self._model.index(self.view.current_position)
                )
            else:
                self.view.setFocus()

            then()

        self._switch(switch)
        self._show_tool()

    def _show_tool(self) -> None:
        self.toolbar.show_tool(self.view.tool, is_managing=self._is_managing)
        self._show_hint()

    def _step_zoom(self, step: int) -> None:
        if not self._is_managing:
            self.view.set_zoom(self.view.zoom * _ZOOM_STEP**step)

    def _show_zoom(self) -> None:
        self.toolbar.show_zoom(self.view.zoom)
        self.status.show_zoom(self.view.zoom)

    @property
    def _current_page(self) -> PageId:
        return self._state.order[self.view.current_position]

    def _on_page_changed(self) -> None:
        """Kaydırırken seçim bulunulan sayfayı izler; çoklu seçim kalır."""
        if len(self.strip.pages.selected_rows()) <= 1:
            self._select_pages([self._current_page])

        self._show_current()

    def _turn_page(self, step: int) -> None:
        position = self.view.current_position + step

        if not self._is_managing and 0 <= position < self._state.page_count:
            self._select_pages([self._state.order[position]])
            self._show_position(position)

    def _show_current(self) -> None:
        self.search.set_position(self.view.current_position)

        for pages in (self.strip.pages, self.grid.pages):
            pages.show_current(self._current_page)

        self.strip.pages.scrollTo(
            self._model.index(self.view.current_position)
        )
        self.status.show_page(
            self.view.current_position, self._state.page_count
        )
        self._show_hint()
        self._describe_canvas()

    def _on_pages_selected(self) -> None:
        rows = self.strip.pages.selected_rows()
        self.grid.show_count(len(rows), self._state.page_count)
        self._show_panels()

        # Şeritte tıklanan sayfa belgede açılır.
        if (
            len(rows) == 1
            and rows[0] != self.view.current_position
            and not self._is_managing
        ):
            self._show_position(rows[0])

    def _show_position(self, position: int) -> None:
        self.view.show_page(position)
        self._show_current()

    def _open_page(self, position: int) -> None:
        self.manage_pages(False)
        self._select_pages([self._state.order[position]])
        self._show_position(position)

    # ------------------------------------------------------------------
    # Arama ve yardım

    def find(self) -> None:
        """Seçili metin aranacak metin olur; açık aramada kutuya geçilir."""
        selected = "" if self.text.is_drafting else self.text.selected_text

        if len(selected) > _LONGEST_QUERY or "\n" in selected:
            selected = ""

        def show() -> None:
            self.search.open()
            self._show_panels()
            self.search_bar.start(selected)

        self.manage_pages(False, show)

    def _toggle_search(self) -> None:
        if self.search.is_open and not self._is_managing:
            self.close_search()
        else:
            self.find()

    def _find_step(self, direction: int) -> None:
        if self.search.is_open and not self._is_managing:
            self.search_bar.step(direction)
        else:
            self.find()

    def close_search(self) -> None:
        """Arama klavyeyle bırakılırsa bulunan geçiş seçilir; düzenlemeye
        oradan devam edilir."""
        had_focus = self._has_search_focus
        match = self.search.active
        self.search.close()
        self._show_panels()

        if had_focus:
            self.view.setFocus()

            if match is not None and self._can_select:
                self._select_match(match)

    @property
    def _has_search_focus(self) -> bool:
        focused = QApplication.focusWidget()

        return self.search_bar.isAncestorOf(
            focused
        ) or self.results.isAncestorOf(focused)

    @property
    def _can_select(self) -> bool:
        return (
            self.view.tool is Tool.SELECT
            and not self.is_busy
            and not self.text.is_drafting
            and not self.text.has_selection
            and not self.images.has_selection
        )

    def _select_match(self, match: Match) -> None:
        layout = self.view.text_of(match.page_id)
        selection: TextSelection | None = (
            layout.match_selection(*match.span) if layout else None
        )

        if selection is not None:
            self.text.select(match.page_id, selection)

    def _list_results(self, is_shown: bool | None = None) -> None:
        if is_shown is None:
            is_shown = self.search_bar.list_button.isChecked()

        self.search_bar.list_button.setChecked(is_shown)
        self._lists_results = is_shown
        self._show_panels()

    def show_shortcuts(self) -> None:
        ShortcutsWindow(self).exec()

    # ------------------------------------------------------------------
    # Metin ve görseller

    @property
    def allows_copying(self) -> bool:
        return self.images.allows_copying

    @allows_copying.setter
    def allows_copying(self, is_allowed: bool) -> None:
        self.images.allows_copying = is_allowed

    def copy(self) -> None:
        # Panel düğmesi odaktayken de yazılmakta olan metin geçerlidir.
        if self.text.is_drafting:
            self.view.input.copy()
        elif self.images.has_selection:
            self.images.copy()
        elif self.text.has_selection:
            self._copy_text()

    def cut(self) -> None:
        if self.text.is_drafting:
            self.view.input.cut()
        elif self.images.has_selection:
            self.images.cut()
        elif self.text.has_selection and not self.text.can_delete:
            self._warn("edit.notice.cannot_cut")
        elif self.text.has_selection and self._copy_text():
            self.text.delete()

    def duplicate_image(self) -> None:
        """Arama veya ölçü kutusuna yazarken görsel çoğaltılmaz."""
        if not isinstance(self.focusWidget(), (QLineEdit, QAbstractSpinBox)):
            self.images.duplicate()

    def _copy_text(self) -> bool:
        """Seçili metnin eksiksiz kopyalandığı kesinse True."""
        copied = self.text.copied
        problem = None

        if not self.allows_copying:
            problem = "edit.notice.copy_forbidden"
        elif not copied.has_letters:
            problem = "edit.notice.copy_unreadable"
        elif not clipboard.write_text(copied.text):
            problem = "edit.notice.copy_failed"
        elif not copied.is_complete:
            problem = "edit.notice.copy_partial"

        if problem is not None:
            self._warn(problem)

        return problem is None

    def _warn(self, key: str) -> None:
        self.notice.show_text(tr(key), is_warning=True)

    def paste(self) -> None:
        if self._is_managing:
            self._warn("edit.notice.paste_on_page")

        if not self._can_add_image:
            return

        mime, mark = clipboard.read(), self.images.copied_mark
        page, center = self._current_page, self.view.visible_center()

        if (
            self.text.takes_paste
            and not self.is_busy
            and self.text.paste(page, center, mime)
        ):
            return

        def paste() -> None:
            # Yapıştırma istenirken görsel daha panoya yazılıyor olabilir.
            is_current = self.images.copied_mark == mark
            self._paste(page, center, mime if is_current else clipboard.read())

        self._run(paste)

    def _paste(self, page: PageId, center: Point, mime: QMimeData) -> None:
        """Hem metin hem görsel sunan program, tablo gibi, metniyle
        yapıştırılır."""
        if not (
            self.text.paste(page, center, mime)
            or self.images.paste(page, center, mime)
        ):
            self.notice.show_text(tr("edit.notice.nothing_to_paste"))

    def insert_image(self, source: Path, position: QPoint) -> None:
        """Görseli, ekranda bırakıldığı yere ekler."""
        found = self.view.spot_at(
            self.view.viewport().mapFromGlobal(position).toPointF()
        )
        page, spot = found or (
            self._current_page,
            self.view.visible_center(),
        )

        if self._can_add_image:
            self._run(lambda: self.images.insert_at(source, page, spot))

    @property
    def _can_add_image(self) -> bool:
        return self._state.text_restriction is None and not self._is_managing

    def select_all(self) -> None:
        if self._is_managing or self.strip.isAncestorOf(self.focusWidget()):
            self.strip.pages.selectAll()
        else:
            self._switch(self._select_page_text)

    def _select_page_text(self) -> None:
        page = self._current_page

        if layout := self.view.text_of(page):
            self.view.text_selected.emit(page, layout.select_all())

    def _escape(self) -> None:
        if self.popover.isVisible():
            self.popover.dismiss()
        elif self._has_search_focus:
            self.close_search()
        elif self.view.abort_drag():
            return
        elif self.text.is_drafting or self.text.has_selection:
            self.text.cancel()
        elif self.images.has_selection:
            self.images.cancel()
        elif self._is_managing:
            self.manage_pages(False)
        elif self.view.tool is not Tool.SELECT:
            self.choose_tool(Tool.SELECT)
        elif self.search.is_open:
            self.close_search()

    def _close_panel(self) -> None:
        """Yazılanlar kaybolmaz: panel kapanır, düzenleme sürer."""
        self._is_panel_closed = True
        self._show_panels()

    def _open_panel(self) -> None:
        self._is_panel_closed = False
        self._show_panels()

    def _show_content(self) -> None:
        if not (
            self.text.is_drafting
            or self.text.has_selection
            or self.images.has_selection
        ):
            self._is_panel_closed = False

        # Eski bir haber, düzenlenen yerin üstünü örtmesin.
        if self._is_drafting and not self.notice.is_warning:
            self.notice.hide()

        self._show_panels()
        self._show_save()
        self._show_history()
        self._show_hint()
        self._describe_canvas()

    def _show_selection(self) -> None:
        self._show_panels()
        self._describe_canvas()

    @property
    def _is_drafting(self) -> bool:
        return self.text.is_drafting or self.images.is_drafting

    def _show_panels(self) -> None:
        # Panel sayfayı kaydırır; sürüklerken imlecin altından kaçmasın.
        if self.view.is_dragging:
            return

        text = None if self._is_managing else self.text.panel_view
        image = None if self._is_managing else self.images.panel_view
        rows = self.strip.pages.selected_rows()
        shows_text = text is not None and not self._is_panel_closed
        shows_image = image is not None and not self._is_panel_closed
        shows_pages = (
            self._is_managing and bool(rows) and not self._is_panel_closed
        )

        if shows_text:
            self.text_panel.show_view(text)

        if shows_image:
            self.image_panel.show_view(image)

        if shows_pages:
            self.page_panel.show_pages(self._state, rows)

        shows_content = shows_text or shows_image
        is_searching = self.search.is_open and not self._is_managing
        # Özellik paneli sonuç listesinin yerini alır.
        shows_results = (
            is_searching and self._lists_results and not shows_content
        )
        self.toolbar.show_search(is_open=is_searching)

        is_shown = {
            self.search_bar: is_searching,
            self.results: shows_results,
            self.text_panel: shows_text,
            self.image_panel: shows_image,
            self.page_panel: shows_pages,
        }

        # Önce yer açılır: iki panelin bir anlığına yan yana durması dar
        # pencereyi büyütür.
        for panel in (panel for panel in is_shown if not is_shown[panel]):
            # Gizlenen paneldeki odak başka bir alana kaçmasın.
            if panel.isAncestorOf(QApplication.focusWidget()):
                self.view.setFocus()

            panel.hide()

        self._make_room(shows_content or shows_results)

        for panel in (panel for panel in is_shown if is_shown[panel]):
            panel.show()

        self.view.set_right_inset(
            panel_width() if shows_content or shows_results else 0
        )

    def _make_room(self, shows_panel: bool) -> None:
        """Dar pencerede yan panel açıkken sayfa şeridi daralır."""
        if shows_panel and not self.strip.is_folded and self._is_narrow:
            self.strip.set_folded(True)
            self._folds_itself = True
        elif not shows_panel and self._folds_itself:
            self.strip.set_folded(False)
            self._folds_itself = False

    @property
    def _is_narrow(self) -> bool:
        return self.width() < scaled_text(_ROOMY)

    def _show_content_menu(
        self, position: QPoint, below: tuple[PageId, int] | None
    ) -> None:
        if self._is_drafting:
            return

        menu = new_menu(self)

        if self.images.has_selection:
            fill_image_menu(menu, self.images)
        elif self.text.has_selection:
            fill_text_menu(
                menu, self.text, copy=self._copy_text, cut=self.cut
            )

        if below is not None:
            menu.addSeparator()
            menu.addAction(
                tr("edit.image.select_below"),
                lambda: self._select_image(*below),
            )

        if not menu.isEmpty():
            menu.popup(position)

    def _select_image(self, page_id: PageId, index: int) -> None:
        # Menü açıkken belge değişmiş olabilir.
        if self.view.analysis_of(page_id) is not None and not self.is_busy:
            self.text.select(page_id, None)
            self.images.select(page_id, index)

    def _show_page_menu(self, position: QPoint) -> None:
        menu = new_menu(self)
        fill_page_menu(menu, self._actions)
        menu.popup(position)

    # ------------------------------------------------------------------
    # Kaydetme

    def save(self) -> None:
        self.image_panel.accept_typed()

        if self.is_busy or self._can_save:
            self._run(lambda: self._can_save and self._open_popover(None))

    def save_then(self, then: Action | None) -> None:
        """Kaydetme kutusunu açar; kayıt başarılı olunca `then` çağrılır."""
        self.image_panel.accept_typed()
        self._run(lambda: self._open_popover(then))

    def _open_popover(self, then: Action | None) -> None:
        self._after_save = then
        self.notice.hide()
        self.popover.open(
            self._save_name
            or f"{Path(self._name).stem}{tr('edit.name_suffix')}"
        )

    def _save_as(self, name: str, folder: Path | None) -> None:
        def done(saved: backend_gateway.SavedEdit) -> None:
            self._save_name = name
            then, self._after_save = self._after_save, None

            # Kayıt sürerken istenen değişiklik belgeyle birlikte kaybolmaz.
            if then is not None and not self._waiting and not self.is_busy:
                then()
            else:
                self._show_saved(saved)

        def failed(error: Exception) -> None:
            if isinstance(error, CompressionCancelled):
                self._show_error(error)
            else:
                self.popover.show_error(explain(error))

        self._submit_change(
            lambda session, check: backend_gateway.save_edited_pdf(
                session, name, folder, check_cancelled=check
            ),
            done,
            failed,
            "edit.status.saving",
        )

    def _show_saved(self, saved: backend_gateway.SavedEdit) -> None:
        actions: list[tuple[str, Action]] = [
            (
                "common.show_in_folder",
                lambda: self._reveal(saved.path),
            )
        ]

        if saved.document_id is not None:
            actions.append(
                (
                    "edit.view",
                    lambda: self.document_open_requested.emit(
                        saved.document_id
                    ),
                )
            )

        self.notice.show_text(
            tr("edit.notice.saved", name=saved.path.name), actions
        )

    def _show_exported(
        self, path: Path, losses: frozenset[ExportLoss]
    ) -> None:
        self.notice.show_text(
            ". ".join(
                (
                    tr("edit.notice.exported", name=path.name),
                    *(
                        tr(f"edit.notice.lost_{loss.value}")
                        for loss in ExportLoss
                        if loss in losses
                    ),
                )
            ),
            [("common.show_in_folder", lambda: self._reveal(path))],
        )

    def _reveal(self, path: Path) -> None:
        try:
            backend_gateway.reveal_in_folder(str(path))
        except backend_gateway.OperationError as error:
            self._show_error(error)

    @property
    def _can_save(self) -> bool:
        return not self.is_busy and (
            self.has_unsaved_changes or self._state.can_undo
        )

    # ------------------------------------------------------------------
    # Son halin gösterilmesi

    def _show_state(self, state: DocumentState) -> None:
        picked = [
            self._state.order[row]
            for row in self.strip.pages.selected_rows()
            if row < self._state.page_count
        ]
        self._state = state
        self.search.set_state(state)
        self.text.set_state(state)
        self.images.set_state(state)

        # Sayfa listesi yenilenirken seçim boşalır; hemen geri konur.
        with QSignalBlocker(self._model_selection):
            self._model.set_state(state)

        self.view.set_state(state)
        self._select_pages(picked)
        self._show_current()
        self._show_state_texts()
        self._on_pages_selected()

        for pages in (self.strip.pages, self.grid.pages):
            pages.request_images()

    def _show_state_texts(self) -> None:
        self.grid.show_count(
            len(self.strip.pages.selected_rows()), self._state.page_count
        )
        self._show_history()
        self._show_save()

    def _show_history(self) -> None:
        is_drafting = self._is_drafting
        self.toolbar.show_history(
            can_undo=self._state.can_undo
            or is_drafting
            or self.images.has_changes,
            can_redo=self._state.can_redo and not is_drafting,
        )

    def _show_save(self) -> None:
        self.status.show_changes(self.has_unsaved_changes)
        self.toolbar.set_save_enabled(self._can_save)

    def _describe_canvas(self) -> None:
        """Çizilen sayfa ve seçim, ekran okuyucuya sözle anlatılır."""
        # Sürüklerken her harfte değil, seçim bitince.
        if self.view.is_dragging:
            return

        place = tr(
            "edit.page_indicator",
            current=self.view.current_position + 1,
            total=self._state.page_count,
        )
        selection = self._selection_text()
        told = selection if place == self._told_place else ""
        self._told_place = place
        description = f"{place}. {selection}" if selection else place

        if description == self.view.accessibleDescription():
            return

        for part in (self.view, self.view.input):
            part.setAccessibleDescription(description)

        announce(self.view, told or description)

    def _selection_text(self) -> str:
        if number := self.images.number:
            return tr("edit.canvas.selected_image", number=number)

        # Yazılan metni ekran okuyucu kutudan okur.
        if self.text.is_drafting or not self.text.has_selection:
            return ""

        return tr(
            "edit.canvas.selected_text",
            text=textwrap.shorten(
                # Sınırdan uzun okunur: kısaltıldığı "…" ile belli olur.
                self.text.beginning(2 * _LONGEST_TOLD),
                _LONGEST_TOLD,
                placeholder="…",
            ),
        )

    def _show_hint(self) -> None:
        self.status.show_hint(tr(key) if (key := self._hint_key()) else "")

    def _hint_key(self) -> str:
        if self._is_managing:
            return "edit.hint.pages"

        if self.text.is_drafting:
            return (
                "edit.hint.typing_lines"
                if self.text.is_multiline
                else "edit.hint.typing"
            )

        if self.text.has_selection:
            return "edit.hint.selected"

        if self.images.has_selection:
            return _IMAGE_HINTS[self.images.mode]

        if self._state.text_restriction is not None:
            return "edit.hint.restricted"

        if self.view.tool is Tool.HAND:
            return ""

        return self._page_hint_key() or _HINTS.get(self.view.tool, "")

    def _page_hint_key(self) -> str:
        """Bulunulan sayfanın metni kullanılamıyorsa nedeni."""
        page = self._state.pages[self._current_page]
        analyzed = self._texts.find(page)

        # Metin ve görsel eklemek için sayfada metin olması gerekmez.
        if analyzed is None or self.view.tool in (Tool.ADD, Tool.IMAGE):
            return ""

        content = analyzed.content
        issues = {issue.kind for issue in content.issues}

        if ContentIssueKind.LIMIT_EXCEEDED in issues:
            return "edit.hint.limit"

        if not content.is_complete:
            return "edit.hint.unreadable"

        if content.glyphs or page.origin.kind is PageKind.BLANK:
            return ""

        return "edit.hint.no_text"

    # ------------------------------------------------------------------
    # Pencere

    def showEvent(self, event: QEvent) -> None:
        super().showEvent(event)
        self.view.setFocus()

    def resizeEvent(self, event: QEvent) -> None:
        super().resizeEvent(event)

        if self.popover.isVisible():
            self.popover.place()

        if not self._is_opening_zoom_set and self.isVisible():
            self._is_opening_zoom_set = True
            self._set_opening_zoom()

    def _set_opening_zoom(self) -> None:
        width = self._state.page_at(0).geometry.physical_size[0]
        room = (
            self.width()
            - self.strip.width()
            - panel_width()
            - _OPENING_MARGIN
        )
        low, high = _OPENING_ZOOM
        self.view.set_zoom(
            max(low, min(high, room / (width * _POINT_PIXELS)))
        )
        self.view.show_page(0)
