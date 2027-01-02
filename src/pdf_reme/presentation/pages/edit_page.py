"""Düzenle ekranı: belgeyi açar, değiştirir ve kapanırken sorar.

Düzenlemenin kendisi `EditorWorkspace`'tedir; her açılan belge için yenisi
kurulur."""

from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QMimeData, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from pdf_reme.domain.document.refusal import DocumentRefusalReason
from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.document_format import signature_note
from pdf_reme.presentation.editor.controls import tr
from pdf_reme.presentation.editor.document_state import (
    DocumentState,
    read_state,
)
from pdf_reme.presentation.editor.image_files import local_image
from pdf_reme.presentation.editor.messages import explain
from pdf_reme.presentation.editor.session_worker import SessionWorker
from pdf_reme.presentation.editor.workspace import EditorWorkspace
from pdf_reme.presentation.encrypted_pdf_resolver import EncryptedPdfResolver
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.widgets.app_dialog import AppDialog
from pdf_reme.presentation.widgets.busy_overlay import BusyOverlay
from pdf_reme.presentation.widgets.file_drop_area import DropOverlay
from pdf_reme.presentation.widgets.pdf_page_select_dialog import (
    PdfPageSelectDialog,
)
from pdf_reme.presentation.widgets.pdf_picker_dialog import PdfPickerDialog
from pdf_reme.presentation.widgets.task_runner import (
    SHUTDOWN_WAIT_MS,
    call_in_background,
)

_BUSY_DELAY_MS = 250
_EMPTY_ICON_SIZE = 44
_SAVE, _DISCARD, _CANCEL = "save", "discard", "cancel"


def _local_pdf_from_mime(mime_data: QMimeData) -> str | None:
    for url in mime_data.urls():
        path = Path(url.toLocalFile())

        if path.is_file() and path.suffix.lower() == ".pdf":
            return str(path)

    return None


def _inspect(
    path: str, resolved: str, resolver: EncryptedPdfResolver
) -> backend_gateway.PdfInfo:
    """Ayrık imza, şifresi çözülmüş kopyanın değil özgün dosyanın yanındadır."""
    return replace(
        call_in_background(backend_gateway.inspect_pdf, resolved),
        detached_signature=backend_gateway.detached_signature_name(path),
        allows_copying=resolver.allows_copying(path),
    )


class EditPage(QWidget):
    document_open_requested = Signal(str)
    # Belge açıkken ana menü simgelere daralır; kullanıcı geri açabilir.
    compact_menu_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._workspace: EditorWorkspace | None = None
        # Şifresi çözülmüş kopyalar, belgeleri kapanınca silinir.
        self._resolvers: list[EncryptedPdfResolver] = []
        self._resolver: EncryptedPdfResolver | None = None
        self._opening: SessionWorker | None = None
        # Açık belge ve içine sayfa eklenen PDF'ler.
        self._sources: list[backend_gateway.PdfInfo] = []
        self._uses_compact_menu = True

        self.setAcceptDrops(True)

        self._stack = QStackedLayout(self)
        self._stack.addWidget(self._build_empty_state())

        self._drop_overlay = DropOverlay(
            self,
            title_key="edit.drop_hint_title",
            body_key="edit.drop_hint_body",
        )
        self._busy_overlay = BusyOverlay(self)
        self._busy_timer = QTimer(self, singleShot=True)
        self._busy_timer.setInterval(_BUSY_DELAY_MS)
        self._busy_timer.timeout.connect(
            lambda: self._busy_overlay.show_busy(
                tr("edit.status.opening"), on_cancel=self._cancel_opening
            )
        )

        self.retranslate_ui()
        self.apply_theme()

    def _build_empty_state(self) -> QWidget:
        zone = QFrame()
        zone.setObjectName("opDropZone")

        self._empty_icon = QLabel()
        self._empty_title = QLabel()
        self._empty_title.setObjectName("opDropZoneTitle")
        self._empty_hint = QLabel()
        self._empty_hint.setObjectName("opDropZoneHint")

        self._pick_button = QPushButton()
        self._pick_button.setObjectName("opPrimaryButton")
        self._pick_button.clicked.connect(self._pick_file)
        self._library_button = QPushButton()
        self._library_button.setObjectName("opSecondaryButton")
        self._library_button.clicked.connect(self._pick_from_library)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)

        for button in (self._pick_button, self._library_button):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            buttons.addWidget(button)

        buttons.addStretch(1)

        column = QVBoxLayout(zone)
        column.setSpacing(10)
        column.addStretch(1)

        for label in (self._empty_icon, self._empty_title, self._empty_hint):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setWordWrap(True)
            column.addWidget(label)

        column.addSpacing(8)
        column.addLayout(buttons)
        column.addStretch(1)

        page = QWidget()
        margins = QVBoxLayout(page)
        margins.setContentsMargins(24, 24, 24, 24)
        margins.addWidget(zone)

        return page

    def retranslate_ui(self) -> None:
        self._empty_title.setText(tr("edit.empty_title"))
        self._empty_hint.setText(tr("edit.empty_hint"))
        self._pick_button.setText(tr("edit.pick_file"))
        self._library_button.setText(tr("edit.pick_source"))
        self._drop_overlay.retranslate_ui()

        if self._workspace is not None:
            self._workspace.refresh()
            self._show_save_warning()

    def apply_theme(self) -> None:
        theme = get_theme_manager()
        self._empty_icon.setPixmap(
            theme.control_icon("fa5s.file-pdf").pixmap(_EMPTY_ICON_SIZE)
        )
        self._pick_button.setIcon(theme.primary_icon("fa5s.folder-open"))
        self._library_button.setIcon(theme.control_icon("fa5s.folder"))
        self._drop_overlay.apply_theme()
        self._busy_overlay.apply_theme()

        if self._workspace is not None:
            self._workspace.refresh()

    # ------------------------------------------------------------------
    # Ana pencere için

    @property
    def workspace(self) -> EditorWorkspace | None:
        return self._workspace

    @property
    def wants_compact_menu(self) -> bool:
        return self._workspace is not None and self._uses_compact_menu

    def has_running_work(self) -> bool:
        return self._opening is not None or (
            self._workspace is not None and self._workspace.is_busy
        )

    def has_unsaved_changes(self) -> bool:
        return (
            self._workspace is not None
            and self._workspace.has_unsaved_changes
        )

    def leave_document(self, then: Callable[[], object]) -> None:
        """Kaydedilmemiş değişiklik varsa ne yapılacağını sorar; belge
        bırakılabilecekse `then` çağrılır."""
        if not self.has_unsaved_changes():
            then()
            return

        choice = AppDialog.choose(
            self,
            title=tr("edit.discard_title"),
            body=tr("edit.discard_body"),
            confirm_text=tr("edit.discard_save"),
            confirm_action=_SAVE,
            extra_actions=[
                (_DISCARD, tr("edit.discard_confirm")),
                (_CANCEL, tr("edit.cancel")),
            ],
            variant="primary",
            icon_name="fa5s.exclamation-triangle",
        )

        if choice == _SAVE:
            self._workspace.save_then(then)
        elif choice == _DISCARD:
            then()

    def shutdown(self) -> None:
        # Süren iş geçici dosyaları kullanır; dosyalar ondan sonra silinir.
        if self._workspace is not None:
            self._workspace.close_document()

        for worker in self.findChildren(SessionWorker):
            worker.shutdown(SHUTDOWN_WAIT_MS)

        for resolver in self._resolvers:
            resolver.clear()

    # ------------------------------------------------------------------
    # Belge açma

    def add_files(self, paths: list[str]) -> None:
        """Bu sayfaya bırakılan ya da ana sayfadan gönderilen PDF'i açar."""
        if not self.has_running_work():
            self.leave_document(lambda: self._open_source(paths[0]))

    def _pick_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("edit.open_dialog_title"), "", "PDF (*.pdf)"
        )

        if path:
            self.add_files([path])

    def _pick_from_library(self) -> None:
        path = PdfPickerDialog.pick(
            self,
            documents=backend_gateway.fetch_library_documents(),
            title=tr("edit.picker_title"),
            body=tr("edit.picker_body"),
        )

        if path:
            self.add_files([path])

    def _open_source(self, path: str) -> None:
        resolver = EncryptedPdfResolver(self)

        try:
            resolved = resolver.resolve(path)

            if resolved is None:
                return

            info = _inspect(path, resolved, resolver)
        except backend_gateway.OperationError as error:
            resolver.clear()
            self._show_error(error)
            return

        worker = SessionWorker(
            partial(backend_gateway.open_editing_session, Path(resolved)),
            self,
        )
        self._resolvers.append(resolver)
        self._drop_copies_with(worker, resolver)
        self._opening = worker
        self._busy_timer.start()

        def opened(state: DocumentState) -> None:
            self._stop_opening()
            self._resolver = resolver
            self._show_document(worker, state, Path(path), info)

        def failed(error: Exception) -> None:
            self._stop_opening()
            worker.close()
            self._show_error(error)

        worker.submit(lambda session, _: read_state(session), opened, failed)

    def _drop_copies_with(
        self, worker: SessionWorker, resolver: EncryptedPdfResolver
    ) -> None:
        def drop() -> None:
            resolver.clear()

            if resolver in self._resolvers:
                self._resolvers.remove(resolver)

        worker.destroyed.connect(drop)

    def _cancel_opening(self) -> None:
        worker = self._opening
        self._stop_opening()

        if worker is not None:
            worker.close()

    def _stop_opening(self) -> None:
        self._opening = None
        self._busy_timer.stop()
        self._busy_overlay.hide_busy()

    def _show_document(
        self,
        worker: SessionWorker,
        state: DocumentState,
        path: Path,
        info: backend_gateway.PdfInfo,
    ) -> None:
        self._drop_workspace()

        workspace = EditorWorkspace(worker, state, path.name, self)
        workspace.allows_copying = info.allows_copying
        workspace.main_menu_requested.connect(self._toggle_menu)
        workspace.open_requested.connect(self._pick_file)
        workspace.library_requested.connect(self._pick_from_library)
        workspace.close_requested.connect(
            lambda: self.leave_document(self._close_document)
        )
        workspace.insert_requested.connect(self._insert_from_pdf)
        workspace.document_open_requested.connect(
            self.document_open_requested
        )
        self._workspace = workspace
        # Menü önce daralır; yoksa iki geniş parça dar pencereyi büyütür.
        self.compact_menu_changed.emit(self.wants_compact_menu)
        self._stack.addWidget(workspace)
        self._stack.setCurrentWidget(workspace)

        self._sources = [info]
        self._show_save_warning()
        self._announce_limits(state, info)

    def _announce_limits(
        self, state: DocumentState, info: backend_gateway.PdfInfo
    ) -> None:
        """Belgede neyin yapılamayacağı ve imzanın kaybolacağı, düzenlemeden
        önce söylenir."""
        reason = state.text_restriction
        lines = [tr(f"edit.restricted.{reason.value}")] if reason else []
        # İmzalı belgenin kısıtlama metni imzadan zaten söz eder.
        note = signature_note(
            tr, [info], embedded=reason is not DocumentRefusalReason.SIGNED
        )

        if note:
            lines.append(note)

        if lines:
            self._workspace.notice.show_text(
                "\n".join(lines), is_warning=True
            )

    def _show_save_warning(self) -> None:
        self._workspace.popover.warn(signature_note(tr, self._sources))

    def _close_document(self) -> None:
        self._drop_workspace()
        self._stack.setCurrentIndex(0)
        self.compact_menu_changed.emit(self.wants_compact_menu)

    def _drop_workspace(self) -> None:
        workspace, self._workspace = self._workspace, None

        if workspace is not None:
            workspace.close_document()
            self._stack.removeWidget(workspace)
            workspace.hide()
            workspace.deleteLater()

    def _toggle_menu(self) -> None:
        self._uses_compact_menu = not self._uses_compact_menu
        self.compact_menu_changed.emit(self.wants_compact_menu)

    def _insert_from_pdf(self) -> None:
        workspace = self._workspace
        path = PdfPickerDialog.pick(
            self,
            documents=backend_gateway.fetch_library_documents(),
            title=tr("edit.insert_picker_title"),
            body=tr("edit.insert_picker_body"),
        )

        if not path:
            return

        # Kopya, açık belge kapanana kadar kullanılır.
        try:
            resolved = self._resolver.resolve(path)

            if resolved is None:
                return

            info = _inspect(path, resolved, self._resolver)
        except backend_gateway.OperationError as error:
            self._show_error(error)
            return

        choice = PdfPageSelectDialog.pick(
            self,
            resolved,
            target_page_count=workspace.state.page_count,
            selected_page=workspace.last_picked,
        )

        if choice is not None:
            pages, after = choice
            workspace.insert_pages(
                Path(resolved),
                [page - 1 for page in pages],
                after,
                lambda: self._on_inserted(workspace, info),
            )

    def _on_inserted(
        self, workspace: EditorWorkspace, info: backend_gateway.PdfInfo
    ) -> None:
        # Kopyalanması yasak belgenin sayfaları da artık bu belgededir.
        workspace.allows_copying &= info.allows_copying

        if info not in self._sources:
            self._sources.append(info)
            self._show_save_warning()

        if note := signature_note(tr, [info]):
            workspace.notice.show_text(note, is_warning=True)

    def _show_error(self, error: Exception) -> None:
        AppDialog.inform(
            self,
            title=tr("edit.error_title"),
            body=explain(error),
            variant="danger",
            icon_name="fa5s.exclamation-triangle",
        )

    # ------------------------------------------------------------------
    # Sürükle-bırak

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._drop_overlay.setGeometry(self.rect())
        self._busy_overlay.setGeometry(self.rect())

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()

        if not self.has_running_work() and _local_pdf_from_mime(mime):
            event.acceptProposedAction()
            self._drop_overlay.raise_()
            self._drop_overlay.show()
        elif self._takes_image(mime):
            # Bırakılacağı yer görünür kalır.
            event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:
        self._drop_overlay.hide()

    def dropEvent(self, event) -> None:
        self._drop_overlay.hide()

        if path := _local_pdf_from_mime(event.mimeData()):
            event.acceptProposedAction()
            # Soru penceresi, sürükleme bittikten sonra açılır.
            QTimer.singleShot(0, lambda: self.add_files([path]))
        elif self._takes_image(event.mimeData()):
            event.acceptProposedAction()
            self._workspace.insert_image(
                local_image(event.mimeData()),
                self.mapToGlobal(event.position().toPoint()),
            )

    def _takes_image(self, mime: QMimeData) -> bool:
        return self._workspace is not None and local_image(mime) is not None
