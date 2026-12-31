"""Bir belgenin düzenleme oturumu: çözümleme, değiştirme, geri alma, kayıt."""

import unicodedata
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import get_ident
from typing import Self

from pdf_reme.application.document_layout.page_layout import (
    PageLayout,
    analyze_layout,
)
from pdf_reme.application.editing.backend import (
    CancelCheck,
    DocumentEditor,
    PageState,
)
from pdf_reme.application.editing.editability import (
    EditAction,
    selection_decision,
)
from pdf_reme.application.editing.history import EditHistory
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.result import EditResult, FontPolicy
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.selection import (
    GlyphKey,
    TextSelection,
    glyph_key,
)
from pdf_reme.domain.document.source import PageReference, StaleReferenceError

_HISTORY_LIMIT = 200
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


@dataclass(frozen=True, slots=True, eq=False)
class _Change:
    page_index: int
    before: PageState
    after: PageState


def _never_cancelled() -> None:
    """İptal istenemeyen işlem."""


class EditingSession:
    """`with` ile kullanılır. Bir işlem hata verirse veya iptal edilirse belge
    ve geçmiş önceki halindedir; oturum kullanılmaya devam eder."""

    def __init__(self, editor: DocumentEditor) -> None:
        self._editor: DocumentEditor | None = editor
        self._thread = get_ident()
        self._is_busy = False
        self._history = EditHistory[_Change](_HISTORY_LIMIT)
        self._pages: OrderedDict[int, AnalyzedPage] = OrderedDict()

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
        return self._usable_editor().page_count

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
        self, index: int, *, check_cancelled: CancelCheck = _never_cancelled
    ) -> AnalyzedPage:
        """Sayfanın güncel içeriği. Yalnızca istenen sayfa okunur."""
        with self._operation() as editor:
            return self._analyzed_page(editor, index, check_cancelled)

    def replace(
        self,
        selection: TextSelection,
        text: str,
        *,
        policy: FontPolicy = FontPolicy.KEEP_ORIGINAL,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> EditResult:
        """Yapılamayan değişiklik EditRefusedError, eski seçim
        StaleReferenceError verir."""
        text = unicodedata.normalize("NFC", text)

        if not all(map(_is_writable, text)):
            raise EditRefusedError(EditRefusalReason.CONTROL_CHARACTER)

        with self._operation() as editor:
            index = selection.page.index
            selection.page.ensure_current(editor.page_reference(index))
            content = self._analyzed_page(editor, index, check_cancelled).content
            selected = _positions(content, selection)

            if selection.text == text:
                raise EditRefusedError(EditRefusalReason.NO_CHANGE)

            decision = selection_decision(
                content,
                selection.glyphs,
                EditAction.REPLACE_TEXT if text else EditAction.DELETE_TEXT,
            )

            if not decision.is_allowed:
                raise EditRefusedError(*decision.reasons)

            edit = editor.replace_text(
                content, selected, text, policy, check_cancelled
            )
            self._history.add(_Change(index, edit.before, edit.after))
            self._pages.pop(index, None)

            return edit.result

    def delete(
        self,
        selection: TextSelection,
        *,
        check_cancelled: CancelCheck = _never_cancelled,
    ) -> EditResult:
        """Metni içerikten kaldırır. Güvenli karartma (redaction) değildir:
        aynı bilgi üst veride, eklerde veya başka sayfada kalabilir."""
        return self.replace(selection, "", check_cancelled=check_cancelled)

    def undo(self) -> PageReference | None:
        """Değişen sayfanın yeni sürümü; geri alınacak bir şey yoksa None."""
        with self._operation() as editor:
            change = self._history.next_undo

            if change is None:
                return None

            page = editor.restore(change.page_index, change.before)
            self._history.undo()
            self._pages.pop(change.page_index, None)

            return page

    def redo(self) -> PageReference | None:
        """`undo` gibi; yinelenecek bir şey yoksa None."""
        with self._operation() as editor:
            change = self._history.next_redo

            if change is None:
                return None

            page = editor.restore(change.page_index, change.after)
            self._history.redo()
            self._pages.pop(change.page_index, None)

            return page

    def discard_changes(self) -> None:
        """Belge kaynaktaki haline döner; geçmiş silinir."""
        with self._operation() as editor:
            editor.restore_all()
            self._forget_changes()

    def save_as(
        self, target: Path, *, check_cancelled: CancelCheck = _never_cancelled
    ) -> None:
        """Yeni bir dosyaya yazar; kaynağın veya var olan bir dosyanın üzerine
        yazılamaz. Oturum açık kalır."""
        with self._operation() as editor:
            editor.save(target, check_cancelled)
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

    def _analyzed_page(
        self, editor: DocumentEditor, index: int, check_cancelled: CancelCheck
    ) -> AnalyzedPage:
        reference = editor.page_reference(index)

        if index not in self._pages:
            content = editor.read_page(reference, check_cancelled)
            layout = analyze_layout(content, check_cancelled)
            check_cancelled()
            self._pages[index] = AnalyzedPage(content, layout)

        self._pages.move_to_end(index)
        self._evict_pages()

        return self._pages[index]

    def _forget_changes(self) -> None:
        self._history = EditHistory[_Change](_HISTORY_LIMIT)
        self._pages.clear()

    def _evict_pages(self) -> None:
        while len(self._pages) > 1 and (
            len(self._pages) > _CACHED_PAGES
            or sum(len(page.content.glyphs) for page in self._pages.values())
            > _CACHED_GLYPHS
        ):
            self._pages.popitem(last=False)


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


def _is_writable(character: str) -> bool:
    """Satır sonu gibi karakterler tek bir komutla yazılamaz."""
    return (
        character.isprintable()
        # Bölünmez boşluk gibi boşluklar da yazdırılamaz sayılıyor.
        or unicodedata.category(character) == "Zs"
    )
