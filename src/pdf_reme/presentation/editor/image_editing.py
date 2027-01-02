"""Görsel seçme, düzenleme ve ekleme: tuval, panel ve oturum arasındaki akış.

Seçili görselin her değişikliği kendiliğinden, tek adımda uygulanır. Kırpma,
değiştirme ve ekleme ise "Uygula" denene kadar taslaktır."""

from collections import deque
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import (
    QBuffer,
    QIODevice,
    QMimeData,
    QObject,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColorSpace, QImage

from pdf_reme.application.editing.image_layout import (
    Alignment,
    FitMode,
    aligned,
    flipped,
    frame_of,
    free_shift,
    in_space,
    moved,
    replaced,
    resolution,
    sides,
    turned,
    with_size,
)
from pdf_reme.application.editing.images import (
    MAX_IMAGE_PIXELS,
    ExportMode,
    ImageAction,
    ImageChange,
    ImageDescription,
    ImagePlacement,
    ImageSelection,
    NewImage,
    PageImage,
    Picture,
)
from pdf_reme.application.editing.pages import PageId, SessionPage
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.session import (
    AnalyzedPage,
    CancelCheck,
    EditingSession,
)
from pdf_reme.domain.document.geometry import Box, Point
from pdf_reme.presentation.editor import clipboard
from pdf_reme.presentation.editor.controls import tr
from pdf_reme.presentation.editor.document_state import DocumentState
from pdf_reme.presentation.editor.image_drafts import (
    DraftMode,
    ImageAnswer,
    ImageDraft,
    ghost_of,
    is_confirmable,
)
from pdf_reme.presentation.editor.image_files import (
    local_image,
    pick_image,
    pick_target,
)
from pdf_reme.presentation.editor.image_layer import (
    Carried,
    first_placement,
    kept_on_page,
)
from pdf_reme.presentation.editor.image_panel import (
    ImagePanel,
    ImagePanelView,
)
from pdf_reme.presentation.editor.messages import (
    explain_image,
    image_refusal_key,
)
from pdf_reme.presentation.editor.page_images import PageImages
from pdf_reme.presentation.editor.page_view import PageView, Tool
from pdf_reme.presentation.editor.session_worker import (
    Job,
    SessionWorker,
    Work,
)
from pdf_reme.presentation.widgets.app_dialog import AppDialog

_PREVIEW_DELAY_MS = 250
# Art arda verilen küçük değişiklikler tek geri alma adımı olur.
_SETTLE_DELAY_MS = 400
_DESCRIBE, _PREVIEW = "describe_image", "preview_image"
_COPY_GAP = 12
_MIN_SIDE = 4
_SRGB = QColorSpace.NamedColorSpace.SRgb
# Değeri kopyanın kendisine özeldir: panodaki, başka bir pencerede kopyalanan
# görsel olabilir.

Then = Callable[[], object]
# İşi, tamamlanınca ve başarısız olunca yapılacakları alır.
RunChange = Callable[
    [Work, Callable[[object], object], Callable[[Exception], object]], object
]


class ImageEditing(QObject):
    # Seçim, taslak veya panelde gösterilecekler değişti.
    changed = Signal()
    # Değişiklik uygulanamadı veya onay bekliyor: nedeni panelde yazar.
    attention_needed = Signal()
    # Bitirmeyi bekleyen işten vazgeçildi.
    finish_dropped = Signal()
    tool_requested = Signal(object)
    failed = Signal(object)
    # Yazılan dosya ve kaybı.
    exported = Signal(object, object)
    # Nedeninin metin anahtarı.
    copy_failed = Signal(str)

    def __init__(
        self,
        worker: SessionWorker,
        view: PageView,
        panel: ImagePanel,
        images: PageImages,
        run_change: RunChange,
        parent: QObject,
    ) -> None:
        super().__init__(parent)

        self._worker = worker
        self._view = view
        self._layer = view.image_layer
        self._panel = panel
        self._images = images
        self._run_change = run_change
        self._state: DocumentState | None = None

        self._draft: ImageDraft | None = None
        self._message = ""
        # Yanıt gelince taslak uygulanacak; sonra `_then` çağrılır.
        self._is_pending = False
        self._then: Then | None = None
        self._is_committing = False
        # Uygulanan iş bitince seçim kalkacak mı?
        self._is_leaving = False
        # Uygulanırken veya seçim değişirken istenen işler; bitince sırayla
        # yapılır.
        self._later: deque[Then] = deque()
        # Tıklanan başka görselin okunması; bitince o seçilir.
        self._reading: Job | None = None
        # Yeri seçilmeyi bekleyen yeni görsel.
        self._carried: NewImage | None = None
        # Kopyalanan veya son yapıştırılan görselin sayfası ve yeri; kesilenin
        # sayfası yoktur, eski yerine yapıştırılabilir.
        self._copied: (
            tuple[PageId | None, NewImage, ImagePlacement] | None
        ) = None
        self._copied_mark = b""
        # Belgenin sahibi içeriğin kopyalanmasını yasaklamış olabilir.
        self.allows_copying = True

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_settled)

        layer = self._layer
        layer.chosen.connect(self.select)
        view.next_image_chosen.connect(self._choose_next)
        layer.dragged.connect(self._on_dragged)
        layer.dropped.connect(self._on_dropped)
        layer.placed.connect(self._place_carried)
        view.text_selected.connect(lambda *_: self.select(None))
        view.added_text_chosen.connect(lambda *_: self.select(None))
        view.spot_chosen.connect(lambda *_: self.select(None))
        view.commit_requested.connect(self._on_commit_requested)
        view.image_nudged.connect(self.nudge)
        view.image_deleted.connect(self.delete)
        view.image_applied.connect(self.apply)
        panel.geometry_changed.connect(self._on_geometry)
        panel.ratio_locked.connect(
            lambda is_locked: setattr(layer, "keeps_ratio", is_locked)
        )
        panel.turn_requested.connect(self.turn)
        panel.flip_requested.connect(self.flip)
        panel.align_requested.connect(self.align)
        panel.crop_requested.connect(self.start_crop)
        panel.crop_cleared.connect(self._clear_crop)
        panel.fit_chosen.connect(self._choose_fit)
        panel.replace_requested.connect(self.pick_replacement)
        panel.duplicate_requested.connect(self.duplicate)
        panel.export_requested.connect(self.export)
        panel.delete_requested.connect(self.delete)
        panel.apply_requested.connect(self.apply)
        panel.cancel_requested.connect(self.cancel)

    # ------------------------------------------------------------------
    # Durum

    def set_state(self, state: DocumentState) -> None:
        self._state = state

    @property
    def has_selection(self) -> bool:
        return self._draft is not None

    @property
    def is_drafting(self) -> bool:
        """Kullanıcı uygulamalı veya vazgeçmeli mi?"""
        return self._draft is not None and self._draft.is_waiting

    @property
    def number(self) -> int:
        """Seçili görselin sayfadaki sırası; belgede değilse 0."""
        selection = self._draft and self._draft.selection

        return selection.index + 1 if selection else 0

    @property
    def has_changes(self) -> bool:
        return self._draft is not None and self._draft.has_changes

    @property
    def mode(self) -> DraftMode | None:
        return self._draft.mode if self._draft else None

    def allows(self, action: ImageAction) -> bool:
        return self._draft is not None and self._draft.allows(action)

    @property
    def panel_view(self) -> ImagePanelView | None:
        draft = self._draft

        if draft is None:
            return None

        geometry = draft.page.geometry
        unit = geometry.user_unit
        shown = draft.placement.outline.bounds
        width, height = sides(frame_of(draft.placement))
        about = draft.new_image or draft.description
        facts = (
            {
                "pixels": (about.width, about.height),
                "format": about.format,
                "has_transparency": about.has_transparency,
                "resolution": resolution(
                    (about.width, about.height), draft.placement, unit
                ),
            }
            if about
            else {}
        )

        return ImagePanelView(
            mode=draft.mode,
            x=shown.left * unit,
            y=(geometry.display_size[1] - shown.top) * unit,
            width=width * unit,
            height=height * unit,
            is_shared=bool(draft.description and draft.description.is_shared),
            is_cropped=draft.placement.crop is not None,
            fit=draft.fit,
            message=self._message,
            refusals={
                action: tr(image_refusal_key(reasons))
                for action in ImageAction
                if (reasons := draft.refusals(action))
            },
            is_waiting=draft.is_waiting,
            can_apply=draft.has_changes
            and (draft.error is None or draft.needs_consent),
            needs_consent=draft.needs_consent,
            **facts,
        )

    # ------------------------------------------------------------------
    # Seçim

    def select(self, page_id: PageId | None, index: int = 0) -> None:
        if self._is_committing:
            return

        had_selection = self._draft is not None
        self._forget()

        if page_id is not None:
            image = self._view.analysis_of(page_id).images[index]
            self._show_selected(page_id, index, image)

        if had_selection or page_id is not None:
            self.changed.emit()

    def _choose_next(self, page_id: PageId, index: int) -> None:
        """Yer değişikliği uygulanmadan tıklanan başka görsel, uygulanınca
        seçilir."""
        if self._view.is_locked and (
            self._is_leaving or not self._is_committing
        ):
            # Tuval, tıklamayı belgenin yeni halinde yineler.
            return

        def choose() -> None:
            self._choose_next(page_id, index)

        if self._waits(choose):
            self._view.forget_press()
            return

        self._view.abort_drag()

        if not self.has_changes:
            self._read_and_select(page_id, index)
        elif self._draft.error is not None:
            self.attention_needed.emit()
        else:
            self._later.appendleft(choose)
            self._commit()

    def _read_and_select(self, page_id: PageId, index: int) -> None:
        """Okunana kadar eski görsel seçili kalır; verilen komutlar yenisini
        bekler."""
        page = self._state.pages[page_id]

        def show(content: AnalyzedPage) -> None:
            self._reading = None

            # Bu arada sürüklenen eski görselin değişikliği kaybolmaz.
            if self.has_changes:
                self._choose_next(page_id, index)
                return

            self._forget()
            self._show_selected(page_id, index, content.images[index])
            self.changed.emit()
            self._do_later()

        def failed(_error: Exception) -> None:
            # Değişiklik uygulandı; okunamaması yalnızca seçimi engeller.
            self._reading = None
            self._later.clear()
            self.finish_dropped.emit()

        self._reading = self._worker.submit(
            lambda session, check: session.page(
                page.id, check_cancelled=check
            ),
            show,
            failed,
            lane=_DESCRIBE,
        )

    def _show_selected(
        self, page_id: PageId, index: int, image: PageImage
    ) -> None:
        page = self._state.pages[page_id]
        placement = in_space(image.placement, page.geometry.to_display)
        self._show(
            ImageDraft(
                page=page,
                placement=placement,
                selection=ImageSelection(page.reference, index),
                original=placement,
                image=image,
            )
        )
        self._describe(self._draft)

    def _describe(self, draft: ImageDraft) -> None:
        selection = draft.selection
        self._worker.submit(
            lambda session, check: session.describe_image(
                selection, check_cancelled=check
            ),
            lambda description: self._on_described(draft, description),
            lambda error: self._on_described_badly(draft, error),
            lane=_DESCRIBE,
        )

    def _on_described(
        self, draft: ImageDraft, description: ImageDescription
    ) -> None:
        draft.description = description

        if draft.mode is not DraftMode.REPLACE:
            draft.ghost = ghost_of(description.picture)

        if draft is self._draft:
            self._view.show_image(draft)
            self._lift(draft)
            self.changed.emit()

    def _on_described_badly(
        self, draft: ImageDraft, error: Exception
    ) -> None:
        if draft is self._draft:
            self._forget()
            self.failed.emit(error)
            self.changed.emit()

    def _lift(self, draft: ImageDraft) -> None:
        """Sayfanın bu görselsiz halini hazırlar: sürüklerken altında kalan
        görünür. Silinemeyen görselin altı bilinmez."""
        if not draft.allows(ImageAction.DELETE) or draft.ghost is None:
            return

        selection = draft.selection

        def keep(preview: object) -> None:
            self._images.hold(preview.source)
            draft.backdrop = preview.source

            if draft is self._draft:
                self._view.show_image(draft)

        self._worker.submit(
            lambda session, check: session.preview_image(
                selection, None, allows_covering=True, check_cancelled=check
            ),
            keep,
            # Görsel, altı bilinmeden de sürüklenebilir.
            lambda _: None,
            lane=_DESCRIBE,
        )

    def _show(self, draft: ImageDraft | None) -> None:
        self._draft = draft
        self._layer.draft = draft
        self._view.show_image(draft)

    # ------------------------------------------------------------------
    # Yerini değiştirme

    def turn(self, quarters: int) -> None:
        self._transform(lambda placement: turned(placement, quarters))

    def flip(self, is_horizontal: bool) -> None:
        self._transform(
            lambda placement: flipped(placement, is_horizontal=is_horizontal)
        )

    def align(self, alignment: Alignment) -> None:
        self._transform(
            lambda placement: aligned(
                placement, alignment, self._draft.page.geometry.display_size
            )
        )

    def nudge(self, x: float, y: float) -> None:
        """Ekrandaki yönde, punto."""
        self._in_turn(lambda: self._nudge(x, y))

    def _nudge(self, x: float, y: float) -> None:
        if self._draft is None or self.mode is DraftMode.CROP:
            return

        unit = self._user_unit
        self._place(lambda placement: moved(placement, x / unit, y / unit))

    def _on_geometry(self, name: str, points: float) -> None:
        self._in_turn(lambda: self._set_geometry(name, points))

    def _set_geometry(self, name: str, points: float) -> None:
        if self._draft is None:
            return

        value = points / self._user_unit
        box = self._draft.placement.outline.bounds

        if name == "x":
            self._place(lambda one: moved(one, value - box.left, 0))
        elif name == "y":
            top = self._draft.page.geometry.display_size[1] - value
            self._place(lambda one: moved(one, 0, top - box.top))
        else:
            self._resize(name, max(value, _MIN_SIDE))

        # Yapılamayan değer panelde kalmaz.
        self.changed.emit()

    def _resize(self, name: str, value: float) -> None:
        width, height = sides(frame_of(self._draft.placement))

        if name == "width":
            scale, size = value / width, (value, height)
        else:
            scale, size = value / height, (width, value)

        if self._panel.keeps_ratio:
            size = width * scale, height * scale
        elif self.mode is DraftMode.REPLACE:
            self._draft.fit = FitMode.FREE

        self._place(lambda placement: with_size(placement, *size))

    @property
    def _user_unit(self) -> float:
        return self._draft.page.geometry.user_unit

    def _transform(
        self, change: Callable[[ImagePlacement], ImagePlacement]
    ) -> None:
        self._in_turn(lambda: self._place(change))

    def _in_turn(self, action: Then) -> None:
        """Yer değişikliği uygulama sürerken de yapılır; yalnızca sırada iş
        varken veya seçim değişirken bekler."""
        if self._later or self.is_choosing:
            self._later.append(action)
        else:
            action()

    def _place(
        self, change: Callable[[ImagePlacement], ImagePlacement]
    ) -> None:
        draft = self._draft

        if draft is None or not draft.allows(ImageAction.TRANSFORM):
            return

        draft.placement = kept_on_page(
            change(draft.placement), draft.page.geometry.display_size
        )
        self._on_placed()

    def _on_dragged(self) -> None:
        if self._draft.mode is DraftMode.REPLACE:
            self._draft.fit = FitMode.FREE

        self._message = ""
        self._view.show_image(self._draft)
        self._panel.show_view(self.panel_view)

    def _on_dropped(self) -> None:
        self._on_placed(is_settled=True)

    def _on_placed(self, *, is_settled: bool = False) -> None:
        """Taslağın yeri değişti; `is_settled` ise hemen uygulanabilir."""
        self._drop_pending()
        self._message = ""
        self._view.show_image(self._draft)
        is_waiting = self._draft.mode is not DraftMode.SELECTED

        if is_settled and not is_waiting:
            self._on_settled()
        else:
            self._timer.start(
                _PREVIEW_DELAY_MS if is_waiting else _SETTLE_DELAY_MS
            )

        self.changed.emit()

    def _on_settled(self) -> None:
        draft = self._draft

        if draft is None or self._is_committing:
            return

        if (
            self._layer.is_dragging
            or self._worker.is_busy
            or self.is_choosing
        ):
            self._timer.start(_SETTLE_DELAY_MS)
        elif draft.mode is not DraftMode.SELECTED:
            self._ask()
        elif draft.has_changes:
            self._commit()

    # ------------------------------------------------------------------
    # Kırpma ve değiştirme

    def start_crop(self) -> None:
        if self._waits(self.start_crop):
            return

        if self._is_idle and self._draft.allows(ImageAction.CROP):
            self._draft.mode = DraftMode.CROP
            self._message = ""
            self._view.show_image(self._draft)
            self.changed.emit()

    def _clear_crop(self) -> None:
        self._draft.placement = ImagePlacement(self._draft.placement.matrix)
        self._on_placed()

    def pick_replacement(self) -> None:
        if self._waits(self.pick_replacement):
            return

        if not self._is_idle or not self._draft.allows(ImageAction.REPLACE):
            return

        draft = self._draft
        path = pick_image(self._view)

        if path is not None:
            self._load(path, lambda image: self._start_replace(draft, image))

    def _start_replace(self, draft: ImageDraft, image: NewImage) -> None:
        if draft is not self._draft:
            return

        draft.mode = DraftMode.REPLACE
        draft.new_image = image
        draft.ghost = ghost_of(image.picture)
        self._choose_fit(FitMode.FIT)

    def _choose_fit(self, fit: FitMode) -> None:
        draft = self._draft
        draft.fit = fit

        if fit is not FitMode.FREE:
            image = draft.new_image
            draft.placement = replaced(
                draft.original, (image.width, image.height), fit
            )

        self._on_placed()

    def _waits(self, action: Then) -> bool:
        """Değişiklik uygulanıyorsa veya seçim değişiyorsa iş sıraya girer ve
        True döner."""
        must_wait = self._is_committing or self.is_choosing

        if must_wait:
            self._later.append(action)

        return must_wait

    def _do_later(self) -> None:
        while self._later and not (self._is_committing or self.is_choosing):
            self._later.popleft()()

    @property
    def is_choosing(self) -> bool:
        """Tıklanan başka görselin seçilmesi bekleniyor mu?"""
        return (
            self._reading is not None
            and not self._reading.cancellation.is_cancelled
        )

    @property
    def _is_idle(self) -> bool:
        """Seçili görselle yeni bir işe başlanabilir mi?"""
        return (
            self.mode is DraftMode.SELECTED
            and not self._is_committing
            and not self._draft.is_waiting
        )

    # ------------------------------------------------------------------
    # Ekleme, kopyalama, dışarı aktarma

    def pick_new(self) -> None:
        """Dosya seçilince yeri tuvalde gösterilir."""
        path = pick_image(self._view)

        if path is None:
            self.tool_requested.emit(Tool.SELECT)
        else:
            self._load(path, self._carry)

    def insert_at(
        self, source: Path | QImage, page_id: PageId, spot: Point
    ) -> None:
        def insert(image: NewImage) -> None:
            page = self._state.pages.get(page_id)

            # Yüklenirken sayfa silinmiş olabilir.
            if page is not None:
                size = image.width, image.height
                self._begin_new(
                    page_id, image, first_placement(page, size, spot)
                )

        self._load(source, insert)

    def _load(
        self, source: Path | QImage, done: Callable[[NewImage], object]
    ) -> None:
        def load(session: EditingSession, _check: CancelCheck) -> NewImage:
            return session.load_image(
                pixels_of(source) if isinstance(source, QImage) else source
            )

        def failed(error: Exception) -> None:
            self.tool_requested.emit(Tool.SELECT)
            self.failed.emit(error)

        self._run_change(load, done, failed)

    def _carry(self, image: NewImage) -> None:
        self._carried = image
        self._layer.carried = Carried(
            image.width, image.height, ghost_of(image.picture)
        )
        self.tool_requested.emit(Tool.IMAGE)

    def _place_carried(
        self, page_id: PageId, placement: ImagePlacement
    ) -> None:
        image, self._carried = self._carried, None
        self.tool_requested.emit(Tool.SELECT)
        self._begin_new(page_id, image, placement)

    def _begin_new(
        self, page_id: PageId, image: NewImage, placement: ImagePlacement
    ) -> None:
        page = self._state.pages[page_id]
        self._forget()
        self._show(
            ImageDraft(
                page=page,
                placement=kept_on_page(placement, page.geometry.display_size),
                mode=DraftMode.INSERT,
                ghost=ghost_of(image.picture),
                new_image=image,
            )
        )
        self._on_placed()

    def duplicate(self) -> None:
        """Kopya, boş yer varsa hemen eklenir; yoksa yerini kullanıcı
        verir."""
        if self._waits(self.duplicate) or not self._can(
            ImageAction.DUPLICATE
        ):
            return

        draft = self._draft
        found = self._view.analysis_of(draft.page.id)
        shift = found and self._free_shift(
            draft.page, draft.placement, found, draft.selection.index
        )

        def insert(image: NewImage) -> None:
            self._begin_new(
                draft.page.id,
                image,
                moved(draft.placement, shift.x, shift.y)
                if shift
                else self._beside(draft.placement),
            )

            if shift:
                self.finish()

        selection = draft.selection
        self._run_change(
            lambda session, check: session.copy_image(
                selection, check_cancelled=check
            ),
            insert,
            self.failed.emit,
        )

    def _can(self, *actions: ImageAction) -> bool:
        """Kısayolun düğme gibi bir ipucu yoktur; ret nedeni bildirilir."""
        if not self._is_idle:
            return False

        for action in actions:
            if reasons := self._draft.refusals(action):
                self.failed.emit(EditRefusedError(*reasons))
                return False

        return True

    def copy(self) -> None:
        if not self._waits(self.copy) and self._can(ImageAction.DUPLICATE):
            self._write_copy(self._draft.page.id, lambda: None)

    def cut(self) -> None:
        """Görsel ancak panoya yazıldığı görülünce silinir."""
        if not self._waits(self.cut) and self._can(
            ImageAction.DUPLICATE, ImageAction.DELETE
        ):
            draft = self._draft
            self._write_copy(
                None,
                lambda: self.delete() if draft is self._draft else None,
            )

    def _may_copy(self) -> bool:
        if not self.allows_copying:
            self.copy_failed.emit("edit.notice.copy_forbidden")

        return self.allows_copying

    def _write_copy(self, source_id: PageId | None, then: Then) -> None:
        if not self._may_copy():
            return

        draft = self._draft
        selection = draft.selection

        def work(
            session: EditingSession, check: CancelCheck
        ) -> tuple[NewImage, Picture]:
            return (
                session.copy_image(selection, check_cancelled=check),
                session.visible_image(selection, check_cancelled=check),
            )

        def keep(result: tuple[NewImage, Picture]) -> None:
            image, picture = result
            mark = uuid4().bytes

            # Öbür belge ve programlar görselin sayfada görünen halini alır.
            if clipboard.write_image(ghost_of(picture), mark):
                self._copied = source_id, image, draft.placement
                self._copied_mark = mark
                then()
            else:
                self.copy_failed.emit("edit.notice.copy_failed")

        self._run_change(work, keep, self.failed.emit)

    def paste(self, page_id: PageId, center: Point, mime: QMimeData) -> bool:
        """Panodaki görseli sayfaya taslak olarak koyar; panoda görsel yoksa
        False. Art arda yapıştırılanlar üst üste binmez."""
        if page_id not in self._state.pages:
            return True

        path = local_image(mime)

        if self._copied and self._copied_mark == mime.data(
            clipboard.IMAGE_MARK
        ):
            self._paste_copied(page_id, *self._copied)
        elif path is not None:
            self.insert_at(path, page_id, center)
        elif mime.hasImage():
            self.insert_at(QImage(mime.imageData()), page_id, center)
        else:
            return False

        return True

    def _paste_copied(
        self,
        page_id: PageId,
        source_id: PageId | None,
        image: NewImage,
        placement: ImagePlacement,
    ) -> None:
        def place(found: AnalyzedPage | None) -> None:
            target = placement

            if found is not None:
                page = self._state.pages[page_id]
                shift = self._free_shift(page, placement, found)
                target = (
                    moved(placement, shift.x, shift.y)
                    if shift
                    else self._beside(placement)
                )

            self._copied = page_id, image, target
            self._begin_new(page_id, image, target)

        if source_id == page_id:
            # Az önce yapıştırılanlar da hesaba katılmalıdır.
            self._run_change(
                lambda session, check: session.page(
                    page_id, check_cancelled=check
                ),
                place,
                self.failed.emit,
            )
        else:
            place(None)

    def _beside(self, placement: ImagePlacement) -> ImagePlacement:
        return moved(placement, _COPY_GAP, -_COPY_GAP)

    def _free_shift(
        self,
        page: SessionPage,
        placement: ImagePlacement,
        found: AnalyzedPage,
        own_index: int | None = None,
    ) -> Point | None:
        geometry = page.geometry
        obstacles = [
            in_space(image.placement, geometry.to_display).outline.bounds
            for index, image in enumerate(found.images)
            if index != own_index
        ]
        obstacles += [block.box for block in found.layout.blocks]

        return free_shift(
            placement.outline.bounds,
            Box(0, 0, *geometry.display_size),
            obstacles,
            _COPY_GAP / geometry.user_unit,
        )

    def export(self, mode: ExportMode) -> None:
        if self._waits(lambda: self.export(mode)):
            return

        if (
            not self._is_idle
            or not self._draft.allows(ImageAction.EXPORT)
            or not self._may_copy()
        ):
            return

        draft = self._draft

        if draft.description is None or (
            mode is ExportMode.ORIGINAL
            and draft.placement.crop is not None
            and not AppDialog.ask(
                self._view,
                title=tr("edit.image.export_original"),
                body=tr("edit.image.export_hidden"),
                confirm_text=tr("edit.image.export_confirm"),
            )
        ):
            return

        target = pick_target(
            self._view,
            tr("edit.image.file_name"),
            mode,
            draft.description.format,
        )

        if target is None:
            return

        selection = draft.selection
        self._run_change(
            lambda session, check: session.export_image(
                selection, mode, target, check_cancelled=check
            ),
            lambda losses: self.exported.emit(target, losses),
            self.failed.emit,
        )

    # ------------------------------------------------------------------
    # Motorun yanıtı

    def _ask(self) -> None:
        draft = self._draft

        if not draft.has_changes:
            return

        key = draft.key
        self._worker.submit(
            _preview_work(draft),
            lambda answer: self._on_answer(draft, answer),
            lambda error: self._on_answer(
                draft, ImageAnswer(key, error=error)
            ),
            lane=_PREVIEW,
        )

    def _on_answer(self, draft: ImageDraft, answer: ImageAnswer) -> None:
        if answer.source is not None:
            self._images.hold(answer.source)

        if draft is not self._draft or answer.key != draft.key:
            return

        draft.answer = answer
        self._message = (
            explain_image(answer.error) if answer.error else ""
        )
        self._view.show_image(draft)
        is_pending, self._is_pending = self._is_pending, False
        then, self._then = self._then, None

        if is_pending and answer.error is None:
            self._commit(then)
        elif is_pending:
            self.attention_needed.emit()

        self.changed.emit()

    # ------------------------------------------------------------------
    # Bitirme

    def finish(self, then: Then | None = None) -> None:
        """Değişikliği uygular, sonra `then` çağrılır ve seçim kalkar;
        `then` yoksa görsel seçili kalır. Uygulanamayan taslak yerinde
        durur."""
        draft = self._draft

        if self._is_committing:
            return

        if self.is_choosing:
            # Sıradaki değişiklikler de uygulanır.
            self._later.append(lambda: self.finish(then))
            return

        self._view.abort_drag()

        if draft is None or not draft.has_changes:
            if then is not None:
                self.select(None)
                then()
            elif draft is not None and draft.is_waiting:
                self.cancel()
        elif draft.current_answer is not None and draft.error is not None:
            self.attention_needed.emit()
        elif (
            draft.mode is DraftMode.SELECTED
            or draft.current_answer is not None
        ):
            self._commit(then)
        else:
            self._timer.stop()
            self._is_pending = True
            self._then = then
            self._ask()

    def apply(self) -> None:
        """Gösterilen uyarıyı kabul etmek de buradan geçer."""
        if self._draft is None or self._is_committing:
            return

        if self._draft.needs_consent:
            self._commit(is_consented=True)
        else:
            self.finish()

    def _on_commit_requested(self) -> None:
        if self._draft is not None:
            self.finish()

    def cancel(self) -> None:
        """Taslaktan seçime, seçimden boş sayfaya döner."""
        draft = self._draft

        if draft is None or self._waits(self.cancel):
            return

        if draft.selection is None or not (
            draft.is_waiting or draft.has_changes
        ):
            self.select(None)
        else:
            self._drop_pending()
            self._revert()
            self._message = ""
            self.changed.emit()

    def _revert(self) -> None:
        """Görsel belgedeki haline döner, seçili kalır."""
        draft = self._draft
        self._timer.stop()
        self._worker.cancel_lanes(_PREVIEW)
        draft.mode = DraftMode.SELECTED
        draft.placement = draft.original
        draft.answer = None

        if draft.new_image is not None:
            draft.new_image = None
            draft.ghost = ghost_of(
                draft.description.picture if draft.description else None
            )

        self._view.show_image(draft)

    def delete(self) -> None:
        if self._waits(self.delete):
            return

        draft = self._draft

        if self.mode is DraftMode.INSERT:
            self.cancel()
        elif self._is_idle and draft.allows(ImageAction.DELETE):
            self._view.abort_drag()
            selection = draft.selection
            self._is_leaving = True
            self._run(
                lambda session, check: session.change_image(
                    selection, None, check_cancelled=check
                ),
                lambda _: self._leave(None),
            )

    def _commit(
        self, then: Then | None = None, *, is_consented: bool = False
    ) -> None:
        draft = self._draft
        placement = draft.placement

        def done(_result: object) -> None:
            if then is not None:
                self._leave(then)
            elif draft.new_image is None:
                self._keep_selected(draft, placement)
            else:
                self._select_new(draft, placement)

        self._is_leaving = then is not None
        self._run(_commit_work(draft, is_consented), done)

    def _leave(self, then: Then | None) -> None:
        self._is_committing = self._is_leaving = False
        self._later.clear()
        self.select(None)

        if then is not None:
            then()

    def _keep_selected(
        self, old: ImageDraft, placement: ImagePlacement
    ) -> None:
        """Belgenin yeni halinde aynı görsel. Uygulanırken yeniden
        taşındıysa o değişiklik de uygulanacaktır."""
        self._is_committing = False
        page = self._state.pages[old.page.id]
        self._show(
            replace(
                old,
                page=page,
                placement=old.placement,
                original=placement,
                selection=ImageSelection(page.reference, old.selection.index),
                mode=DraftMode.SELECTED,
                answer=None,
            )
        )
        self._message = ""

        if self._draft.description is None:
            self._describe(self._draft)
        elif self._draft.backdrop is None:
            self._lift(self._draft)

        if self._draft.has_changes:
            self._timer.start(_SETTLE_DELAY_MS)

        self.changed.emit()
        self._do_later()

    def _select_new(
        self, old: ImageDraft, committed: ImagePlacement
    ) -> None:
        """Eklenen veya değişen görselin belgedeki yeri okunur; o zamana kadar
        önizlemesi görünür kalır. Bu sırada yeniden taşındıysa o değişiklik
        de uygulanacaktır."""
        page = self._state.pages[old.page.id]
        old.page = page
        index = old.selection.index if old.selection else None
        self._view.show_image(old)

        def read(
            session: EditingSession, check: CancelCheck
        ) -> tuple[int, PageImage, ImageDescription]:
            images = session.page(page.id, check_cancelled=check).images
            # Eklenen görsel sayfadaki son görseldir.
            found = len(images) - 1 if index is None else index
            description = session.describe_image(
                ImageSelection(page.reference, found), check_cancelled=check
            )

            return found, images[found], description

        def show(answer: tuple[int, PageImage, ImageDescription]) -> None:
            self._is_committing = False
            found, image, description = answer
            placement = in_space(image.placement, page.geometry.to_display)
            self._message = ""
            is_moved = old.placement != committed
            self._show(
                ImageDraft(
                    page=page,
                    placement=old.placement if is_moved else placement,
                    selection=ImageSelection(page.reference, found),
                    original=placement,
                    image=image,
                    description=description,
                    ghost=ghost_of(description.picture),
                    # Sayfanın yeni hali çizilene kadar önizlemesi durur.
                    answer=replace(old.answer, key=(placement, None))
                    if old.answer
                    else None,
                )
            )
            self._lift(self._draft)

            if is_moved:
                self._timer.start(_SETTLE_DELAY_MS)

            self.changed.emit()
            self._do_later()

        # Değişiklik uygulandı; okunamaması yalnızca seçimi kaldırır.
        self._run_change(read, show, lambda _: self._leave(None))

    def _run(self, work: Work, done: Callable[[object], object]) -> None:
        self._timer.stop()
        self._is_committing = True
        self._run_change(work, done, self._on_refused)

    def _on_refused(self, error: Exception) -> None:
        self._is_committing = self._is_leaving = False
        self._later.clear()
        draft = self._draft
        self._message = explain_image(error)

        if draft.mode is not DraftMode.SELECTED or is_confirmable(error):
            draft.answer = ImageAnswer(draft.key, error=error)
            self._view.show_image(draft)
            # Kullanıcı kabul edeceği sonucu görür.
            self._ask()
        else:
            self._revert()

        self.attention_needed.emit()
        self.changed.emit()

    def _drop_pending(self) -> None:
        if self._is_pending:
            self._is_pending = False
            self._then = None
            self.finish_dropped.emit()

    def forget_carried(self) -> None:
        self._carried = None
        self._layer.carried = None
        self._layer.forget_aim()

    def _forget(self) -> None:
        if self._reading is not None:
            # Sıradaki işler artık seçilmeyecek görsel içindi.
            self._reading = None
            self._later.clear()

        self._view.abort_drag()
        self._timer.stop()
        self._worker.cancel_lanes(_DESCRIBE)
        self._worker.cancel_lanes(_PREVIEW)
        self._drop_pending()
        self._message = ""
        self._show(None)


def pixels_of(image: QImage) -> Picture | bytes:
    """Panodaki görsel. Renk profili veya gri tonu olan, bunları da taşıyan
    PNG'ye çevrilir."""
    if image.isNull():
        raise EditRefusedError(EditRefusalReason.IMAGE_UNREADABLE)

    if image.width() * image.height() > MAX_IMAGE_PIXELS:
        # Çevirmek de bellek isterdi.
        raise EditRefusedError(EditRefusalReason.IMAGE_TOO_LARGE)

    space = image.colorSpace()

    if image.isGrayscale() or (
        space.isValid() and space != QColorSpace(_SRGB)
    ):
        return _png_bytes(image)

    pixels = image.convertToFormat(QImage.Format.Format_RGBA8888)

    return Picture(pixels.width(), pixels.height(), bytes(pixels.constBits()))


def _png_bytes(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")

    return bytes(buffer.data())


def _in_document(draft: ImageDraft) -> ImagePlacement:
    """Taslağın yeri, sayfanın kendi uzayında."""
    return in_space(
        draft.placement, draft.page.geometry.to_display.inverse()
    )


def _preview_work(draft: ImageDraft) -> Work:
    key, selection, image = draft.key, draft.selection, draft.new_image
    page_id, placement = draft.page.id, _in_document(draft)

    def work(session: EditingSession, check: CancelCheck) -> ImageAnswer:
        def ask(*, allows_covering: bool) -> ImageAnswer:
            options = {
                "allows_covering": allows_covering,
                "check_cancelled": check,
            }
            preview = (
                session.preview_new_image(page_id, image, placement, **options)
                if selection is None
                else session.preview_image(
                    selection, ImageChange(placement, image), **options
                )
            )

            return ImageAnswer(key, preview.source)

        try:
            return ask(allows_covering=False)
        except Exception as error:
            if not is_confirmable(error):
                raise

            # Onay istenen sonuç yine de gösterilir.
            return replace(ask(allows_covering=True), error=error)

    return work


def _commit_work(draft: ImageDraft, is_consented: bool) -> Work:
    selection, image = draft.selection, draft.new_image
    page_id, placement = draft.page.id, _in_document(draft)

    def work(session: EditingSession, check: CancelCheck) -> None:
        options = {"allows_covering": is_consented, "check_cancelled": check}

        if selection is None:
            session.insert_image(page_id, image, placement, **options)
        else:
            session.change_image(
                selection, ImageChange(placement, image), **options
            )

    return work
