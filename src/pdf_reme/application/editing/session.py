"""Bir belgenin düzenleme oturumu: çözümleme, değiştirme, geri alma, kayıt."""

import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from threading import get_ident
from typing import Self

from pdf_reme.application.document_layout.page_layout import (
    PageLayout,
    analyze_layout,
)
from pdf_reme.application.document_layout.text_search import has_unknown
from pdf_reme.application.editing.backend import (
    CancelCheck,
    DocumentEditor,
    PageChange,
    PageState,
    PreparedEdit,
)
from pdf_reme.application.editing.editability import (
    EditAction,
    selection_decision,
)
from pdf_reme.application.editing.history import EditHistory
from pdf_reme.application.editing.images import (
    ExportLoss,
    ExportMode,
    ImageChange,
    ImageDescription,
    ImagePlacement,
    ImageSelection,
    NewImage,
    PageImage,
    Picture,
)
from pdf_reme.application.editing.new_text import (
    NewText,
    PlacedText,
    SelectedStyle,
    TextFormat,
)
from pdf_reme.application.editing.pages import (
    HistoryStep,
    PageEditError,
    PageEditReason,
    PageId,
    RenderSource,
    SessionPage,
)
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
    RefusalReason,
)
from pdf_reme.application.editing.result import EditResult, FontPolicy
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.refusal import DocumentRefusalReason
from pdf_reme.domain.document.selection import (
    GlyphKey,
    TextSelection,
    glyph_key,
)
from pdf_reme.domain.document.source import (
    PageReference,
    StaleReferenceError,
)
from pdf_reme.domain.document.text import Glyph

_HISTORY_LIMIT = 200
_QUARTER_TURN = 90
_FULL_TURN = 360
# 200.000 harflik en büyük sayfa düzeni ve arama dizinleriyle 360-530 MiB
# tutar. Bellekte en çok o kadar harf kalır; gezinirken komşu sayfalar yeniden
# okunmaz.
_CACHED_GLYPHS = 200_000
_CACHED_PAGES = 16


class SessionClosedError(Exception):
    """Kapanmış oturumun kullanılması bir program hatasıdır."""


class SessionThreadError(Exception):
    """PDF nesneleri iş parçacığı güvenli değildir. Oturum, onu açan iş
    parçacığında kullanılır; başka yerden yalnızca iptal istenebilir."""


class SessionBusyError(Exception):
    """İptal denetimi, süren işlemin içinden çağrılır. Oradan başlatılan ikinci
    bir işlem yarım kalmış belgeyle çalışırdı."""


@dataclass(frozen=True, slots=True)
class AnalyzedPage:
    content: PageContent
    layout: PageLayout
    # `content.images` sırasıyla.
    images: tuple[PageImage, ...] = ()


@dataclass(frozen=True, slots=True)
class SearchablePage:
    # `PageLayout.search_text` ile aynıdır.
    text: str
    # Yanlışsa sayfada metni bilinmeyen yazı vardır; orada aranamaz.
    is_complete: bool


@dataclass(frozen=True, slots=True)
class SelectionDescription:
    """Seçilen metnin, değiştirilmeden önce arayüzde gösterilecek hali."""

    # Boş değilse metin değiştirilemez.
    reasons: frozenset[RefusalReason]
    style: SelectedStyle | None = None
    # Yeni metnin eni farklıysa onunla birlikte kayacak harfler.
    following: tuple[Glyph, ...] = ()


@dataclass(frozen=True, slots=True)
class EditPreview:
    """Doğrulanmış ama uygulanmamış değişiklik."""

    source: RenderSource
    result: EditResult | None


_KEEP_FORMAT = TextFormat()
_Order = tuple[PageId, ...]


@dataclass(frozen=True, slots=True, eq=False)
class _Step:
    """Geçmişin bir adımı: değişen sayfa halleri ve sıranın iki hali."""

    pages: tuple[PageId, ...]
    changes: tuple[PageChange, ...]
    order_before: _Order
    order_after: _Order

    @property
    def result(self) -> HistoryStep:
        return HistoryStep(self.pages, self.order_before != self.order_after)


def _never_cancelled() -> None:
    """İptal istenemeyen işlem."""


class EditingSession:
    """`with` ile kullanılır. Bir işlem hata verirse veya iptal edilirse belge
    ve geçmiş önceki halindedir; oturum kullanılmaya devam eder."""

    def __init__(self, editor: DocumentEditor) -> None:
        self._editor: DocumentEditor | None = editor
        self._thread = get_ident()
        self._is_busy = False
        self._order = editor.source_order
        self._history = EditHistory[_Step](_HISTORY_LIMIT)
        self._pages: OrderedDict[PageId, AnalyzedPage] = OrderedDict()
        # Önizlenen değişiklik uygulanırken yeniden hazırlanmaz.
        self._prepared: tuple[Hashable, PreparedEdit] | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Kaydedilmemiş değişiklikler atılır; kaynak zaten değişmemiştir."""
        if self._editor is None:
            return

        with self._operation() as editor:
            editor.close()
            self._editor = None
            self._forget_changes()

    @property
    def page_count(self) -> int:
        return len(self.order)

    @property
    def order(self) -> tuple[PageId, ...]:
        """Sayfaların güncel sırası."""
        self._usable_editor()

        return self._order

    @property
    def text_restriction(self) -> DocumentRefusalReason | None:
        """None değilse metin işlemleri reddedilir; sayfa işlemleri çalışır."""
        return self._usable_editor().text_restriction

    @property
    def can_undo(self) -> bool:
        return self._history.next_undo is not None

    @property
    def can_redo(self) -> bool:
        return self._history.next_redo is not None

    @property
    def has_unsaved_changes(self) -> bool:
        return not self._history.is_saved

    def page(
        self, page_id: PageId, *, check_cancelled: CancelCheck = _never_cancelled
    ) -> AnalyzedPage:
        """Sayfanın güncel içeriği. Yalnızca istenen sayfa okunur."""
        with self._operation() as editor:
            self._require_page(page_id)

            return self._analyzed_page(editor, page_id, check_cancelled)

    def page_text(
        self, page_id: PageId, *, check_cancelled: CancelCheck = _never_cancelled
    ) -> SearchablePage:
        """Okunan sayfa bellekte tutulmaz: arama, ekrandaki sayfaları
        bellekten atmaz."""
        with self._operation() as editor:
            self._require_page(page_id)
            known = self._pages.get(page_id)

            if known is not None:
                return _searchable(known.content, known.layout)

            content = editor.read_page(
                editor.page_reference(page_id), check_cancelled
            )

            return _searchable(
                content, analyze_layout(content, check_cancelled)
            )

    def describe(self, page_id: PageId) -> SessionPage:
        with self._operation() as editor:
            self._require_page(page_id)

            return editor.describe(page_id)

    def render_source(self, page_id: PageId) -> RenderSource:
        """Sayfayı güncel haliyle çizdirecek dosya. Belgenin bütünü diske
        yazılmaz."""
        with self._operation() as editor:
            self._require_page(page_id)

            return editor.render_source(page_id)

    def describe_selection(
        self,
        selection: TextSelection,
        *,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> SelectionDescription:
        with self._operation() as editor:
            content, selected = self._located(
                editor, selection, check_cancelled
            )
            decision = selection_decision(
                content, selection.glyphs, EditAction.REPLACE_TEXT
            )

            if not decision.is_allowed:
                return SelectionDescription(decision.reasons)

            try:
                style, following = editor.describe_text(content, selected)
            except EditRefusedError as error:
                return SelectionDescription(error.reasons)

            return SelectionDescription(
                frozenset(),
                style,
                tuple(content.glyphs[index] for index in following),
            )

    def preview(
        self,
        selection: TextSelection,
        text: str,
        *,
        format: TextFormat = _KEEP_FORMAT,
        policy: FontPolicy = FontPolicy.KEEP_ORIGINAL,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> EditPreview:
        """`replace` ile aynı denetimler; belge ve geçmiş değişmez. Çizim
        dosyası bir sonraki işleme kadar geçerlidir."""
        with self._operation() as editor:
            edit = self._replacement(
                editor, selection, text, format, policy, check_cancelled
            )

            return EditPreview(edit.source, edit.result)

    def replace(
        self,
        selection: TextSelection,
        text: str,
        *,
        format: TextFormat = _KEEP_FORMAT,
        policy: FontPolicy = FontPolicy.KEEP_ORIGINAL,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> EditResult:
        """Yapılamayan değişiklik EditRefusedError, eski seçim
        StaleReferenceError verir."""
        with self._operation() as editor:
            edit = self._replacement(
                editor, selection, text, format, policy, check_cancelled
            )
            page = self._commit(editor, edit)

            return replace(edit.result, page=page)

    def delete(
        self,
        selection: TextSelection,
        *,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> EditResult:
        """Metni içerikten kaldırır. Güvenli karartma (redaction) değildir:
        aynı bilgi üst veride, eklerde veya başka sayfada kalabilir."""
        return self.replace(selection, "", check_cancelled=check_cancelled)

    def added_texts(self, page_id: PageId) -> tuple[PlacedText, ...]:
        """Bu oturumda sayfaya eklenen metinler, eklenme sırasıyla."""
        with self._operation() as editor:
            self._require_page(page_id)

            return editor.added_texts(page_id)

    def measure_text(self, text: NewText) -> PlacedText:
        with self._operation() as editor:
            return editor.measure(_normalized(text))

    def preview_added_texts(
        self,
        page_id: PageId,
        texts: Iterable[NewText],
        *,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> EditPreview:
        """`set_added_texts` ile aynı denetimler; belge değişmez."""
        with self._operation() as editor:
            edit = self._addition(
                editor,
                page_id,
                tuple(map(_normalized, texts)),
                check_cancelled,
            )

            return EditPreview(edit.source, None)

    def set_added_texts(
        self,
        page_id: PageId,
        texts: Iterable[NewText],
        *,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> None:
        """Sayfaya eklenen metinlerin yeni hali: ekleme, değiştirme, taşıma ve
        silme. Tek geçmiş adımıdır; değişiklik yoksa adım oluşmaz."""
        with self._operation() as editor:
            texts = tuple(map(_normalized, texts))

            if texts != self._added(editor, page_id):
                self._commit(
                    editor,
                    self._addition(editor, page_id, texts, check_cancelled),
                )

    def describe_image(
        self,
        image: ImageSelection,
        *,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> ImageDescription:
        """Eski seçim StaleReferenceError verir; öbür görsel işlemleri de."""
        with self._operation() as editor:
            content = self._image_page(editor, image, check_cancelled)

            return editor.describe_image(content, image.index, check_cancelled)

    def load_image(self, source: Path | bytes | Picture) -> NewImage:
        with self._operation() as editor:
            return editor.load_image(source)

    def copy_image(
        self,
        image: ImageSelection,
        *,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> NewImage:
        with self._operation() as editor:
            content = self._image_page(editor, image, check_cancelled)

            return editor.copy_image(content, image.index, check_cancelled)

    def visible_image(
        self,
        image: ImageSelection,
        *,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> Picture:
        """Görselin sayfada göründüğü gibi kırpılmış ve döndürülmüş hali."""
        with self._operation() as editor:
            content = self._image_page(editor, image, check_cancelled)

            return editor.visible_image(content, image.index, check_cancelled)

    def export_image(
        self,
        image: ImageSelection,
        mode: ExportMode,
        target: Path,
        *,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> frozenset[ExportLoss]:
        """Var olan hedef FileExistsError verir; hatada dosya kalmaz."""
        with self._operation() as editor:
            content = self._image_page(editor, image, check_cancelled)

            return editor.export_image(
                content, image.index, mode, target, check_cancelled
            )

    def preview_image(
        self,
        image: ImageSelection,
        change: ImageChange | None,
        *,
        allows_covering: bool = False,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> EditPreview:
        """`change_image` ile aynı denetimler; belge değişmez."""
        with self._operation() as editor:
            edit = self._image_change(
                editor, image, change, allows_covering, check_cancelled
            )

            return EditPreview(edit.source, None)

    def change_image(
        self,
        image: ImageSelection,
        change: ImageChange | None,
        *,
        allows_covering: bool = False,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> None:
        """Yalnızca seçilen kullanımı değiştirir, `change` yoksa siler; tek
        geçmiş adımıdır. `allows_covering`, kullanıcının `CONFIRMABLE_REASONS`
        sonuçlarını kabul ettiğini söyler."""
        with self._operation() as editor:
            self._commit(
                editor,
                self._image_change(
                    editor, image, change, allows_covering, check_cancelled
                ),
            )

    def preview_new_image(
        self,
        page_id: PageId,
        image: NewImage,
        placement: ImagePlacement,
        *,
        allows_covering: bool = False,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> EditPreview:
        with self._operation() as editor:
            edit = self._new_image(
                editor,
                page_id,
                image,
                placement,
                allows_covering,
                check_cancelled,
            )

            return EditPreview(edit.source, None)

    def insert_image(
        self,
        page_id: PageId,
        image: NewImage,
        placement: ImagePlacement,
        *,
        allows_covering: bool = False,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> None:
        """Sayfanın var olan içeriğinin üstüne; sayfadaki son görsel olur."""
        with self._operation() as editor:
            self._commit(
                editor,
                self._new_image(
                    editor,
                    page_id,
                    image,
                    placement,
                    allows_covering,
                    check_cancelled,
                ),
            )

    def move_pages(self, page_ids: Iterable[PageId], position: int) -> None:
        """Seçilen sayfalar kendi aralarındaki sırayla, kalan sayfaların
        arasındaki `position` yerine taşınır."""
        with self._operation():
            moved = self._selected(page_ids)
            rest = [page for page in self._order if page not in moved]
            _require_position(position, len(rest))
            order = (*rest[:position], *moved, *rest[position:])

            if order != self._order:
                self._record(moved, order)

    def rotate_pages(self, page_ids: Iterable[PageId], degrees: int) -> None:
        """Saat yönünde, sayfanın o anki açısına göre; tek geçmiş adımı."""
        with self._operation() as editor:
            pages = self._selected(page_ids)

            if degrees % _QUARTER_TURN:
                raise PageEditError(PageEditReason.INVALID_ANGLE)

            if degrees % _FULL_TURN:
                self._record(
                    pages, self._order, editor.rotate(pages, degrees)
                )

    def delete_pages(self, page_ids: Iterable[PageId]) -> None:
        with self._operation():
            deleted = self._selected(page_ids)

            if len(deleted) == len(self._order):
                raise PageEditError(PageEditReason.ALL_PAGES)

            self._record(
                deleted,
                tuple(page for page in self._order if page not in deleted),
            )

    def duplicate_pages(self, page_ids: Iterable[PageId]) -> tuple[PageId, ...]:
        """Her kopya aslının hemen ardındadır ve ondan bağımsızdır."""
        with self._operation() as editor:
            sources = self._selected(page_ids)
            copies = dict(zip(sources, editor.duplicate(sources), strict=True))
            order = tuple(
                page
                for source in self._order
                for page in (source, copies.get(source))
                if page is not None
            )
            self._record(tuple(copies.values()), order)

            return tuple(copies.values())

    def insert_blank_page(self, position: int) -> PageId:
        """Boyutu, önündeki (baştaysa ardındaki) sayfanın görünen boyutudur."""
        with self._operation() as editor:
            _require_position(position, len(self._order))
            page = editor.add_blank(self._order[max(position - 1, 0)])
            self._insert((page,), position)

            return page

    def insert_pages(
        self,
        source: Path,
        indexes: Iterable[int],
        position: int,
        *,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> tuple[PageId, ...]:
        """Başka PDF'in 0 tabanlı sayfalarını verilen sırayla ekler."""
        with self._operation() as editor:
            _require_position(position, len(self._order))
            pages = editor.insert(source, tuple(indexes), check_cancelled)
            self._insert(pages, position)

            return pages

    def undo(self) -> HistoryStep | None:
        """Geri alınan adım; geri alınacak bir şey yoksa None."""
        with self._operation() as editor:
            step = self._history.next_undo

            if step is None:
                return None

            self._restore(
                editor,
                {change.page: change.before for change in step.changes},
                step.order_before,
            )
            self._history.undo()

            return step.result

    def redo(self) -> HistoryStep | None:
        """`undo` gibi; yinelenecek bir şey yoksa None."""
        with self._operation() as editor:
            step = self._history.next_redo

            if step is None:
                return None

            self._restore(
                editor,
                {change.page: change.after for change in step.changes},
                step.order_after,
            )
            self._history.redo()

            return step.result

    def discard_changes(self) -> None:
        """Belge kaynaktaki haline döner; geçmiş silinir."""
        with self._operation() as editor:
            editor.restore_all()
            self._order = editor.source_order
            self._forget_changes()
            self._release_unused(editor)

    def save_as(
        self,
        target: Path,
        *,
        marks_saved: bool = True,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> None:
        """Yeni bir dosyaya yazar; kaynağın veya var olan bir dosyanın üzerine
        yazılamaz. Oturum açık kalır. Dosyanın kaydı daha sonra geri
        alınabilecekse `marks_saved` kapatılır, kayıt kesinleşince
        `mark_saved` çağrılır."""
        with self._operation() as editor:
            editor.save(target, self._order, check_cancelled)

            if marks_saved:
                self._history.mark_saved()

    def mark_saved(self) -> None:
        with self._operation():
            self._history.mark_saved()

    @contextmanager
    def _operation(self) -> Iterator[DocumentEditor]:
        editor = self._usable_editor()

        if self._is_busy:
            raise SessionBusyError("Oturumda süren bir işlem var.")

        self._is_busy = True

        try:
            yield editor
        finally:
            self._is_busy = False

    def _usable_editor(self) -> DocumentEditor:
        if self._editor is None:
            raise SessionClosedError("Oturum kapatıldı.")

        if get_ident() != self._thread:
            raise SessionThreadError("Oturum başka bir iş parçacığına ait.")

        return self._editor

    def _located(
        self,
        editor: DocumentEditor,
        selection: TextSelection,
        check_cancelled: CancelCheck,
    ) -> tuple[PageContent, tuple[int, ...]]:
        index = selection.page.index

        if index not in self._order:
            raise StaleReferenceError("Seçilen sayfa belgede yok.")

        selection.page.ensure_current(editor.page_reference(index))
        content = self._analyzed_page(editor, index, check_cancelled).content

        return content, _positions(content, selection)

    def _replacement(
        self,
        editor: DocumentEditor,
        selection: TextSelection,
        text: str,
        format: TextFormat,
        policy: FontPolicy,
        check_cancelled: CancelCheck,
    ) -> PreparedEdit:
        text = unicodedata.normalize("NFC", text)

        if not all(map(_is_writable, text)):
            raise EditRefusedError(EditRefusalReason.CONTROL_CHARACTER)

        content, selected = self._located(editor, selection, check_cancelled)
        key = (content.page, selected, text, format, policy)

        if (edit := self._already_prepared(key)) is not None:
            return edit

        if selection.text == text and format.is_empty:
            raise EditRefusedError(EditRefusalReason.NO_CHANGE)

        decision = selection_decision(
            content,
            selection.glyphs,
            EditAction.REPLACE_TEXT if text else EditAction.DELETE_TEXT,
        )

        if not decision.is_allowed:
            raise EditRefusedError(*decision.reasons)

        self._prepared = None
        edit = self._within_budget(
            editor,
            lambda: editor.prepare_text(
                content, selected, text, format, policy, check_cancelled
            ),
        )
        self._prepared = key, edit

        return edit

    def _image_page(
        self,
        editor: DocumentEditor,
        image: ImageSelection,
        check_cancelled: CancelCheck,
    ) -> PageContent:
        index = image.page.index

        if index not in self._order:
            raise StaleReferenceError("Seçilen sayfa belgede yok.")

        image.page.ensure_current(editor.page_reference(index))

        return self._analyzed_page(editor, index, check_cancelled).content

    def _image_change(
        self,
        editor: DocumentEditor,
        image: ImageSelection,
        change: ImageChange | None,
        allows_covering: bool,
        check_cancelled: CancelCheck,
    ) -> PreparedEdit:
        content = self._image_page(editor, image, check_cancelled)

        return self._prepare(
            editor,
            (image, change, allows_covering),
            lambda: editor.prepare_image(
                content, image.index, change, allows_covering, check_cancelled
            ),
        )

    def _new_image(
        self,
        editor: DocumentEditor,
        page_id: PageId,
        image: NewImage,
        placement: ImagePlacement,
        allows_covering: bool,
        check_cancelled: CancelCheck,
    ) -> PreparedEdit:
        self._require_page(page_id)
        page = editor.page_reference(page_id)

        return self._prepare(
            editor,
            (page, image, placement, allows_covering),
            lambda: editor.prepare_new_image(
                page_id, image, placement, allows_covering, check_cancelled
            ),
        )

    def _addition(
        self,
        editor: DocumentEditor,
        page_id: PageId,
        texts: tuple[NewText, ...],
        check_cancelled: CancelCheck,
    ) -> PreparedEdit:
        self._require_page(page_id)

        return self._prepare(
            editor,
            (editor.page_reference(page_id), texts),
            lambda: editor.prepare_added_texts(
                page_id, texts, check_cancelled
            ),
        )

    def _added(
        self, editor: DocumentEditor, page_id: PageId
    ) -> tuple[NewText, ...]:
        self._require_page(page_id)

        return tuple(placed.text for placed in editor.added_texts(page_id))

    def _prepare(
        self,
        editor: DocumentEditor,
        key: Hashable,
        prepare: Callable[[], PreparedEdit],
    ) -> PreparedEdit:
        """Önizlenen değişiklik uygulanırken yeniden hazırlanmaz."""
        if (edit := self._already_prepared(key)) is not None:
            return edit

        self._prepared = None
        edit = self._within_budget(editor, prepare)
        self._prepared = key, edit

        return edit

    def _within_budget(
        self, editor: DocumentEditor, prepare: Callable[[], PreparedEdit]
    ) -> PreparedEdit:
        try:
            return prepare()
        except EditRefusedError as error:
            if (
                EditRefusalReason.SESSION_FULL not in error.reasons
                or not self._history.undone
            ):
                raise

        # Değişiklik uygulanınca yinelenecek adımlar silinecek; verileri o
        # zamana kadar durur ama yeni değişikliğe engel olmaz.
        with editor.sparing_unused(*self._reachable(self._history.done)):
            return prepare()

    def _already_prepared(self, key: Hashable) -> PreparedEdit | None:
        if self._prepared is None or self._prepared[0] != key:
            return None

        return self._prepared[1]

    def _commit(
        self, editor: DocumentEditor, edit: PreparedEdit
    ) -> PageReference:
        page = editor.commit(edit)
        self._prepared = None
        self._record(
            (edit.page,),
            self._order,
            (PageChange(edit.page, edit.before, edit.after),),
        )

        return page

    def _require_page(self, page_id: PageId) -> None:
        if page_id not in self._order:
            raise IndexError(f"Sayfa yok: {page_id}")

    def _selected(self, page_ids: Iterable[PageId]) -> tuple[PageId, ...]:
        """Seçilen sayfalar, tekrarsız ve belgedeki sırasıyla."""
        wanted = set(page_ids)

        if not wanted:
            raise PageEditError(PageEditReason.NO_PAGES)

        if not wanted.issubset(self._order):
            raise PageEditError(PageEditReason.UNKNOWN_PAGE)

        return tuple(page for page in self._order if page in wanted)

    def _insert(self, pages: tuple[PageId, ...], position: int) -> None:
        order = (*self._order[:position], *pages, *self._order[position:])
        self._record(pages, order)

    def _record(
        self,
        pages: tuple[PageId, ...],
        order: tuple[PageId, ...],
        changes: tuple[PageChange, ...] = (),
    ) -> None:
        is_forgotten = self._history.add(
            _Step(pages, changes, self._order, order)
        )
        self._order = order
        self._forget_pages(change.page for change in changes)

        if is_forgotten:
            self._release_unused(self._usable_editor())

    def _release_unused(self, editor: DocumentEditor) -> None:
        history = self._history
        editor.release_unused(
            *self._reachable((*history.done, *history.undone))
        )

    def _reachable(
        self, steps: tuple[_Step, ...]
    ) -> tuple[list[PageChange], set[PageId]]:
        """Adımların değişiklikleri ve gösterebileceği sayfalar."""
        pages = set(self._order)

        for step in steps:
            pages.update(step.order_before, step.order_after)

        return [change for step in steps for change in step.changes], pages

    def _restore(
        self,
        editor: DocumentEditor,
        states: dict[PageId, PageState],
        order: tuple[PageId, ...],
    ) -> None:
        if states:
            editor.restore(states)

        self._order = order
        self._forget_pages(states)

    def _forget_pages(self, pages: Iterable[PageId]) -> None:
        for page in pages:
            self._pages.pop(page, None)

    def _analyzed_page(
        self, editor: DocumentEditor, index: int, check_cancelled: CancelCheck
    ) -> AnalyzedPage:
        reference = editor.page_reference(index)

        if index not in self._pages:
            content = editor.read_page(reference, check_cancelled)
            layout = analyze_layout(content, check_cancelled)
            images = editor.images(content, check_cancelled)
            check_cancelled()
            self._pages[index] = AnalyzedPage(content, layout, images)

        self._pages.move_to_end(index)
        self._evict_pages()

        return self._pages[index]

    def _forget_changes(self) -> None:
        self._prepared = None
        self._history = EditHistory[_Step](_HISTORY_LIMIT)
        self._pages.clear()

    def _evict_pages(self) -> None:
        while len(self._pages) > 1 and (
            len(self._pages) > _CACHED_PAGES
            or sum(len(page.content.glyphs) for page in self._pages.values())
            > _CACHED_GLYPHS
        ):
            self._pages.popitem(last=False)


def _searchable(content: PageContent, layout: PageLayout) -> SearchablePage:
    text = layout.search_text.text

    return SearchablePage(
        text,
        content.is_complete
        and not content.unresolved_text
        and not has_unknown(text),
    )


def _positions(
    content: PageContent, selection: TextSelection
) -> tuple[int, ...]:
    """Seçilen harflerin içerikteki yerleri. Sayfada bulunmayan veya oradakiyle
    aynı olmayan harf bu içerikten seçilmemiştir."""
    wanted = set(map(glyph_key, selection.glyphs))
    found: dict[GlyphKey, int] = {
        key: position
        for position, glyph in enumerate(content.glyphs)
        if (key := glyph_key(glyph)) in wanted
    }

    if len(found) != len(wanted) or any(
        content.glyphs[found[glyph_key(glyph)]] != glyph
        for glyph in selection.glyphs
    ):
        raise StaleReferenceError("Seçim sayfanın güncel içeriğine ait değil.")

    return tuple(found[glyph_key(glyph)] for glyph in selection.glyphs)


def _require_position(position: int, count: int) -> None:
    if not 0 <= position <= count:
        raise PageEditError(PageEditReason.INVALID_POSITION)


def _normalized(text: NewText) -> NewText:
    return replace(text, text=unicodedata.normalize("NFC", text.text))


def _is_writable(character: str) -> bool:
    """Satır sonu gibi karakterler tek bir komutla yazılamaz."""
    return (
        character.isprintable()
        # Bölünmez boşluk gibi boşluklar da yazdırılamaz sayılıyor.
        or unicodedata.category(character) == "Zs"
    )
