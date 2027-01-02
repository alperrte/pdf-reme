"""Metin seçme, değiştirme ve ekleme: tuval, panel ve oturum arasındaki akış.

Yazılan metin taslaktır; motor onu kısa bir beklemeden sonra denetler ve
sonucu çizer. Belge ancak taslak uygulanınca, tek adımda değişir."""

import re
from collections.abc import Callable
from typing import NamedTuple

from PySide6.QtCore import QMimeData, QObject, QTimer, Signal

from pdf_reme.application.document_layout.page_layout import PageLayout
from pdf_reme.application.document_layout.selected_text import (
    CopiedText,
    copied_text,
    readable_text,
)
from pdf_reme.application.editing.new_text import NewText
from pdf_reme.application.editing.pages import PageId
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.application.editing.session import (
    CancelCheck,
    EditingSession,
    SelectionDescription,
)
from pdf_reme.domain.document.geometry import Matrix, Point
from pdf_reme.domain.document.selection import TextSelection
from pdf_reme.presentation.editor.clipboard import plain_text
from pdf_reme.presentation.editor.controls import tr
from pdf_reme.presentation.editor.document_state import DocumentState
from pdf_reme.presentation.editor.drafts import (
    DEFAULT_SIZE,
    AddedTextDraft,
    Answer,
    Draft,
    ReplacementDraft,
    color_name,
    rgb,
    with_format,
)
from pdf_reme.presentation.editor.messages import explain, refusal_key
from pdf_reme.presentation.editor.page_images import PageImages
from pdf_reme.presentation.editor.page_view import PageView
from pdf_reme.presentation.editor.session_worker import SessionWorker, Work
from pdf_reme.presentation.editor.text_lines import FAMILY_NAMES, wrapped
from pdf_reme.presentation.editor.text_panel import TextPanel, TextPanelView

_PREVIEW_DELAY_MS = 250
_DESCRIBE, _PREVIEW = "describe", "preview"
# Tıklanan nokta ilk satırın ortasına yakın düşer.
_CLICK_HEIGHT = 0.55
# Yapıştırılan metnin sayfa kenarından uzaklığı.
_PASTE_MARGIN = 36
_SUBSET_PREFIX = re.compile(r"^[A-Z]{6}\+")
_WORD_START = re.compile(r"(?<=[a-z])(?=[A-Z])")

Then = Callable[[], object]
# İşi, tamamlanınca ve başarısız olunca yapılacakları alır.
RunChange = Callable[
    [Work, Callable[[object], object], Callable[[Exception], object]], object
]


class _Copied(NamedTuple):
    """Seçimin, hangi metin düzeninden okunduğuyla birlikte metni."""

    selection: TextSelection
    layout: PageLayout
    content: CopiedText


class TextEditing(QObject):
    # Seçim, taslak veya panelde gösterilecekler değişti.
    changed = Signal()
    # Taslak uygulanamadı veya onay bekliyor: nedeni panelde yazar.
    attention_needed = Signal()
    # Bitirmeyi bekleyen işten vazgeçildi.
    finish_dropped = Signal()

    def __init__(
        self,
        worker: SessionWorker,
        view: PageView,
        panel: TextPanel,
        images: PageImages,
        run_change: RunChange,
        parent: QObject,
    ) -> None:
        super().__init__(parent)

        self._worker = worker
        self._view = view
        self._images = images
        self._run_change = run_change
        self._state: DocumentState | None = None

        self._page_id: PageId | None = None
        self._selection: TextSelection | None = None
        self._copied: _Copied | None = None
        # Birden çok satıra yayılan seçim kopyalanır veya silinir; değiştirilmez.
        self._is_block = False
        # Klavyeyle uzatılan seçimin sabit ve oynayan uçlarındaki sözcükler.
        self._ends: tuple[int, int] | None = None
        self._text = ""
        self._description: SelectionDescription | None = None
        self._draft: Draft | None = None
        self._message = ""
        # Seçim anlaşılınca taslağa geçilecek.
        self._starts_draft = False
        # Yanıt gelince uygulanıp bu yapılacak.
        self._pending: Then | None = None
        # Belge değişirken seçim ve taslak olduğu gibi kalır.
        self._is_committing = False

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_PREVIEW_DELAY_MS)
        self._timer.timeout.connect(self._ask)

        view.text_selected.connect(self.select)
        view.edit_requested.connect(self.edit)
        view.spot_chosen.connect(self._add_at)
        view.added_text_chosen.connect(self._choose_added)
        view.draft_moved.connect(self._on_draft_changed)
        view.commit_requested.connect(self.finish)
        view.input.edited.connect(self._on_edited)
        view.input.start_requested.connect(self.start)
        view.input.commit_requested.connect(self.finish)
        view.input.cancel_requested.connect(self.cancel)
        view.input.delete_requested.connect(self.delete)
        view.input.step_requested.connect(self._step)
        view.input.extend_requested.connect(self._extend)
        panel.changed.connect(self._on_property)
        panel.apply_requested.connect(self.finish)
        panel.cancel_requested.connect(self.cancel)
        panel.delete_requested.connect(self.delete)

    # ------------------------------------------------------------------
    # Durum

    def set_state(self, state: DocumentState) -> None:
        self._state = state

    @property
    def is_drafting(self) -> bool:
        return self._draft is not None or self._is_typing_ahead

    @property
    def _is_typing_ahead(self) -> bool:
        """Seçim daha anlaşılmadan yazılmaya başlandı; taslak birazdan açılır."""
        return self._draft is None and self._view.input.is_drafting

    @property
    def has_selection(self) -> bool:
        return self._selection is not None

    @property
    def can_edit(self) -> bool:
        """Seçili metin değiştirilebilir mi?"""
        return (
            self._description is not None
            and self.can_delete
            and not self._is_block
        )

    @property
    def can_delete(self) -> bool:
        """Seçim henüz anlaşılmadıysa silme denenebilir; motor denetler."""
        return (
            self._selection is not None
            and not self._is_restricted
            and not (self._description and self._description.reasons)
        )

    @property
    def _is_restricted(self) -> bool:
        return self._state.text_restriction is not None

    @property
    def has_changes(self) -> bool:
        return self._is_typing_ahead or (
            self._draft is not None and self._draft.has_changes
        )

    @property
    def is_multiline(self) -> bool:
        return isinstance(self._draft, AddedTextDraft)

    @property
    def copied(self) -> CopiedText:
        """Seçimin panoya yazılacak metni."""
        layout = self._layout

        if layout is None or self._selection is None:
            return CopiedText("", is_complete=True)

        known = self._copied

        if (
            known is None
            or known.selection is not self._selection
            or known.layout is not layout
        ):
            known = _Copied(
                self._selection, layout, copied_text(layout, self._selection)
            )
            self._copied = known

        return known.content

    @property
    def selected_text(self) -> str:
        return self.copied.text

    def beginning(self, length: int) -> str:
        """Seçimin yaklaşık ilk `length` harfi; uzun seçimin tamamı okunmaz."""
        layout = self._layout

        if layout is None or self._selection is None:
            return ""

        first = TextSelection(self._selection.glyphs[:length])

        return copied_text(layout, first).text

    @property
    def _layout(self) -> PageLayout | None:
        return self._view.text_of(self._page_id)

    @property
    def panel_view(self) -> TextPanelView | None:
        """Seçim henüz anlaşılmadıysa None."""
        if isinstance(self._draft, AddedTextDraft):
            return self._added_view(self._draft)

        if isinstance(self._draft, ReplacementDraft):
            return self._replacement_view(self._draft)

        if self._description is None:
            return None

        return self._selection_view(self._description)

    def _selection_view(
        self, description: SelectionDescription
    ) -> TextPanelView:
        style = description.style

        if style is None:
            return TextPanelView(
                size=DEFAULT_SIZE,
                color=color_name(rgb("#000000")),
                document_font="",
                message=self._message,
                is_editable=False,
            )

        return TextPanelView(
            size=style.size * self._user_unit,
            color=color_name(style.color or rgb("#000000")),
            is_bold=style.is_bold,
            is_italic=style.is_italic,
            document_font=font_label(style.font_name),
            message=self._message,
            moves_rest=bool(description.following),
            is_editable=self.can_edit,
        )

    def _replacement_view(self, draft: ReplacementDraft) -> TextPanelView:
        return TextPanelView(
            size=draft.size * self._user_unit,
            color=draft.color,
            is_bold=draft.is_bold,
            is_italic=draft.is_italic,
            family=draft.format.family,
            document_font=font_label(draft.style.font_name),
            message=self._message or self._substitution_note(draft),
            moves_rest=bool(draft.description.following)
            and draft.error is None,
            is_drafting=True,
            can_apply=draft.has_changes and draft.error is None,
        )

    def _added_view(self, draft: AddedTextDraft) -> TextPanelView:
        answer = draft.current_answer
        lost = answer is not None and answer.lost_italic

        return TextPanelView(
            size=draft.size * self._user_unit,
            color=draft.color,
            is_bold=draft.is_bold,
            is_italic=draft.is_italic,
            family=draft.family,
            alignment=draft.alignment,
            message=self._message
            or (tr("edit.text.lost_italic") if lost else ""),
            is_drafting=True,
            can_apply=draft.has_changes and draft.error is None,
        )

    def _substitution_note(self, draft: ReplacementDraft) -> str:
        answer = draft.current_answer

        if answer is None or answer.preview is None:
            return ""

        chosen = FAMILY_NAMES.get(draft.format.family, "")
        others = sorted(
            {
                family_label(name)
                for name in answer.preview.result.substitute_fonts
            }
            - {chosen}
        )
        notes = []

        if others:
            notes.append(
                tr("edit.text.substituted", font=", ".join(others))
            )

        if answer.lost_italic:
            notes.append(tr("edit.text.lost_italic"))

        return " ".join(notes)

    @property
    def _user_unit(self) -> float:
        page = self._state.pages.get(self._page_id)

        return page.geometry.user_unit if page else 1

    # ------------------------------------------------------------------
    # Seçim

    def select(
        self, page_id: PageId | None, selection: TextSelection | None
    ) -> None:
        if self.is_drafting or self._is_committing:
            return

        self._forget()

        if selection is not None:
            self._hold(page_id, selection)

        self.changed.emit()

    def _hold(self, page_id: PageId, selection: TextSelection) -> None:
        layout = self._view.text_of(page_id)
        self._page_id = page_id
        self._selection = selection
        self._is_block = not layout.is_on_one_line(selection)
        self._text = (
            "" if self._is_block else readable_text(layout, selection)
        )
        self._view.show_selection(page_id, selection)
        self._view.input.hold(
            self._text,
            is_editable=not (self._is_block or self._is_restricted),
        )

        if not self._is_restricted:
            self._worker.submit(
                lambda session, check: session.describe_selection(
                    selection, check_cancelled=check
                ),
                self._on_described,
                self._on_described_badly,
                lane=_DESCRIBE,
            )

    def edit(self, page_id: PageId, selection: TextSelection) -> None:
        self.select(page_id, selection)
        self.start()

    def _step(self, step: int) -> None:
        """Önceki veya sonraki sözcüğü seçer."""
        if ends := self._word_ends:
            current = (ends[1] if self._ends else ends[step > 0]) + step
            self._select_words(current, current)

    def _extend(self, step: int) -> None:
        """Seçimin oynayan ucunu bir sözcük kaydırır."""
        if ends := self._word_ends:
            first, last = ends if self._ends or step > 0 else ends[::-1]
            self._select_words(first, last + step)

    @property
    def _word_ends(self) -> tuple[int, int] | None:
        """Seçimin sabit ve oynayan ucundaki sözcükler."""
        layout = self._layout

        if self._ends or layout is None or self._selection is None:
            return self._ends

        found = [
            number
            for glyph in self._selection.glyphs
            if (number := layout.word_number(glyph)) is not None
        ]

        return (found[0], found[-1]) if found else None

    def _select_words(self, first: int, last: int) -> None:
        page_id, layout = self._page_id, self._layout

        if 0 <= last < len(layout.words):
            self.select(page_id, layout.words_between(first, last))
            self._ends = first, last
            self._view.reveal_selection()

    def _on_described(self, description: SelectionDescription) -> None:
        self._description = description

        is_typing_ahead = self._is_typing_ahead

        if description.reasons:
            # Değiştirilemeyen metin yine gezilir ve kopyalanır.
            self._view.input.hold(self._text, is_editable=False)
            self._starts_draft = False
            self._message = tr(refusal_key(description.reasons))

            if is_typing_ahead:
                self._drop_pending()
                self.attention_needed.emit()
        elif self._is_block:
            self._message = tr("edit.text.block")
        else:
            self._view.show_selection(
                self._page_id,
                self._selection,
                TextSelection(description.following)
                if description.following
                else None,
            )

            if self._starts_draft:
                self._start_replacement()
                then, self._pending = self._pending, None

                if then is not None:
                    self.finish(then)

        self.changed.emit()

    def _on_described_badly(self, error: Exception) -> None:
        self._forget()
        self._message = explain(error)
        self.changed.emit()

    # ------------------------------------------------------------------
    # Taslak

    def start(self) -> None:
        """Seçili metni değiştirmeye başlar."""
        if (
            self._draft is not None
            or self._is_committing
            or not self.can_delete
            or self._is_block
        ):
            return

        if self._description is None:
            self._starts_draft = True
        else:
            self._start_replacement()
            self.changed.emit()

    @property
    def takes_paste(self) -> bool:
        """Yapıştırılan, yazılanın içine veya seçili metnin yerine mi
        girecek?"""
        return not self._is_committing and (
            self.is_drafting or (self.can_delete and not self._is_block)
        )

    def paste(self, page_id: PageId, center: Point, mime: QMimeData) -> bool:
        """Panodaki metin düzenlenen veya seçili metne, yoksa sayfada yeni
        bir kutuya girer. Metin yoksa False."""
        if not plain_text(mime).strip():
            return False

        if self.takes_paste:
            self._view.input.insertFromMimeData(mime)
        elif not self._is_committing and page_id in self._state.pages:
            self._add_at(page_id, center)
            self._view.input.insertFromMimeData(mime)
            self._fit_pasted(self._draft, center)

        return True

    def _fit_pasted(self, draft: AddedTextDraft, center: Point) -> None:
        """Uzun satırlar sayfaya sığacak yerden bölünür; kutu, sayfanın
        dışına taşmadan `center` çevresine konur."""
        geometry = draft.page.geometry
        width, height = geometry.display_size
        margin = _PASTE_MARGIN / geometry.user_unit
        draft.text = wrapped(
            draft.text,
            draft.family,
            max(1, (width - 2 * margin) / draft.size),
        )
        box = draft.lines.box
        side, rise = box.width() * draft.size, box.height() * draft.size
        left = min(center.x - side / 2, width - margin - side)
        top = max(center.y + rise / 2, margin + rise)
        draft.position = geometry.to_display.inverse().apply(
            Point(max(left, margin), min(top, height - margin))
        )
        self._begin_added(draft)
        self._on_draft_changed()

    def _start_replacement(self) -> None:
        self._starts_draft = False
        text = self._view.input.toPlainText()
        self._draft = ReplacementDraft(
            page=self._state.pages[self._page_id],
            text=text,
            selection=self._selection,
            original=self._text,
            style=self._description.style,
            description=self._description,
        )
        self._message = ""

        # Yazmaya başlandıysa imleç yerindedir.
        if text == self._text:
            self._view.input.resume()

        self._view.show_draft(self._draft)
        self._timer.start()

    def _add_at(self, page_id: PageId, point: Point) -> None:
        if self._is_committing:
            return

        self._forget()
        page = self._state.pages[page_id]
        geometry = page.geometry
        size = DEFAULT_SIZE / geometry.user_unit
        # Metin, sayfa nasıl duruyorsa ona göre dik yazılır.
        up = Matrix.rotation(geometry.rotation).apply(Point(0, 1))
        self._page_id = page_id
        self._begin_added(
            AddedTextDraft(
                page=page,
                text="",
                position=Point(
                    point.x + up.x * size * _CLICK_HEIGHT,
                    point.y + up.y * size * _CLICK_HEIGHT,
                ),
                size=size,
                rotation=geometry.rotation,
            )
        )

    def _choose_added(self, page_id: PageId, index: int) -> None:
        self._forget()
        self._page_id = page_id
        placed = self._state.added_texts[page_id]
        draft = AddedTextDraft.of(
            self._state.pages[page_id], index, placed[index]
        )
        others = self._other_texts(draft)
        self._begin_added(draft)
        self._worker.submit(
            lambda session, check: session.preview_added_texts(
                page_id, others, check_cancelled=check
            ),
            lambda base: self._keep_base(draft, base),
            lane=_DESCRIBE,
        )

    def _begin_added(self, draft: AddedTextDraft) -> None:
        self._draft = draft
        self._view.input.begin(draft.text, multiline=True)
        self._view.show_draft(draft)
        self.changed.emit()

    def _keep_base(self, draft: AddedTextDraft, base: object) -> None:
        self._images.hold(base.source)
        draft.base = base

        if draft is self._draft:
            self._view.show_draft(draft)

    def _other_texts(self, draft: AddedTextDraft) -> list[NewText]:
        placed = self._state.added_texts.get(draft.page.id, ())

        return [
            one.text for index, one in enumerate(placed)
            if index != draft.index
        ]

    def _page_texts(self, draft: AddedTextDraft) -> list[NewText]:
        """Taslakla birlikte sayfadaki eklenmiş metinlerin tamamı."""
        texts = self._other_texts(draft)

        if draft.value is not None:
            position = len(texts) if draft.index is None else draft.index
            texts.insert(position, draft.value)

        return texts

    def _on_edited(self, text: str) -> None:
        if self._draft is None:
            # İlk harf seçili metnin yerine yazıldı.
            self._drop_pending()
            self.start()
            return

        self._draft.text = text
        self._on_draft_changed()

    def _on_property(self, name: str, value: object) -> None:
        if self._is_committing:
            return

        if self._draft is None:
            self.start()

        draft = self._draft

        if name == "color":
            value = rgb(value)
        elif name == "size":
            value /= self._user_unit

        if isinstance(draft, ReplacementDraft):
            draft.format = with_format(
                draft.style, draft.format, **{name: value}
            )
        elif isinstance(draft, AddedTextDraft):
            if name == "alignment":
                draft.align(value)
            else:
                setattr(draft, "rgb" if name == "color" else name, value)
        else:
            return

        self._on_draft_changed()

    def _on_draft_changed(self) -> None:
        self._drop_pending()
        self._message = ""
        self._view.show_draft(self._draft)
        self._timer.start()
        self.changed.emit()

    # ------------------------------------------------------------------
    # Motorun yanıtı

    def _ask(self) -> None:
        draft = self._draft

        if draft is None or not draft.has_changes or draft.current_answer:
            return

        if isinstance(draft, ReplacementDraft):
            work = _replacement_work(draft)
        elif draft.value is None:
            return
        else:
            work = _added_text_work(draft, self._page_texts(draft))

        key = draft.key
        self._worker.submit(
            work,
            lambda answer: self._on_answer(draft, answer),
            lambda error: self._on_answer(draft, Answer(key, error=error)),
            lane=_PREVIEW,
        )

    def _on_answer(self, draft: Draft, answer: Answer) -> None:
        if answer.preview is not None:
            self._images.hold(answer.preview.source)

        if draft is not self._draft or answer.key != draft.key:
            return

        draft.answer = answer
        self._message = explain(answer.error) if answer.error else ""
        self._view.show_draft(draft)
        then, self._pending = self._pending, None
        needs_look = (
            isinstance(draft, ReplacementDraft)
            and answer.policy is not draft.policy
        )

        # Yazı tipi değişecekse kullanıcı önce sonucu görür.
        if then is not None and answer.error is None and not needs_look:
            self._commit(draft, answer, then)
        elif then is not None:
            self.attention_needed.emit()

        self.changed.emit()

    # ------------------------------------------------------------------
    # Bitirme

    def finish(self, then: Then = lambda: None) -> None:
        """Taslağı uygular, sonra `then` çağrılır. Uygulanamayan taslak
        yerinde kalır."""
        draft = self._draft

        if self._is_committing:
            return

        if self._is_typing_ahead:
            self._pending = then
            return

        if draft is None or not draft.has_changes:
            self.cancel()
            then()
            return

        answer = draft.current_answer

        if draft.is_emptied:
            self.delete(then)
        elif answer is None:
            self._timer.stop()
            self._pending = then
            self._ask()
        elif answer.error is None:
            self._commit(draft, answer, then)
        else:
            self.attention_needed.emit()

    def cancel(self) -> None:
        if not self._is_committing:
            self._forget()
            self.changed.emit()

    def delete(self, then: Then = lambda: None) -> None:
        """Seçili metni veya düzenlenen eklenmiş metni siler."""
        draft = self._draft

        if self._is_committing:
            return

        if isinstance(draft, AddedTextDraft):
            if draft.original is None:
                self.cancel()
            else:
                self._run(_set_added(draft, self._other_texts(draft)), then)
        elif self._selection is not None and not self.can_delete:
            self.attention_needed.emit()
        elif self._selection is not None:
            selection = self._layout.with_word_space(self._selection)
            self._run(
                lambda session, check: session.delete(
                    selection, check_cancelled=check
                ),
                then,
            )

    def _commit(self, draft: Draft, answer: Answer, then: Then) -> None:
        if isinstance(draft, ReplacementDraft):
            work = _commit_replacement(draft, answer.policy)
        else:
            work = _set_added(draft, self._page_texts(draft))

        self._run(work, then)

    def _run(self, work: Work, then: Then = lambda: None) -> None:
        def done(_result: object) -> None:
            self._is_committing = False
            self.cancel()
            then()

        self._timer.stop()
        self._is_committing = True
        self._view.input.setReadOnly(True)
        self._run_change(work, done, self._on_refused)

    def _on_refused(self, error: Exception) -> None:
        self._is_committing = False
        self._view.input.setReadOnly(self._is_block)
        self._message = explain(error)

        if self._draft is not None:
            self._draft.answer = Answer(self._draft.key, error=error)
            self._view.show_draft(self._draft)

        self.attention_needed.emit()
        self.changed.emit()

    def _drop_pending(self) -> None:
        if self._pending is not None:
            self._pending = None
            self.finish_dropped.emit()

    def _forget(self) -> None:
        self._timer.stop()
        self._worker.cancel_lanes(_DESCRIBE)
        self._worker.cancel_lanes(_PREVIEW)
        self._page_id = None
        self._selection = None
        self._copied = None
        self._is_block = False
        self._ends = None
        self._text = ""
        self._description = None
        self._draft = None
        self._message = ""
        self._starts_draft = False
        self._drop_pending()
        self._view.input.release()
        self._view.show_selection(None, None)
        self._view.show_draft(None)


def font_label(name: str) -> str:
    """"ABCDEF+LiberationSans-Bold" yerine "Liberation Sans Bold"."""
    plain = _SUBSET_PREFIX.sub("", name).replace("-", " ").replace(",", " ")

    return _WORD_START.sub(" ", plain)


def family_label(name: str) -> str:
    """Stil adı olmadan."""
    return font_label(_SUBSET_PREFIX.sub("", name).partition("-")[0])


def _replacement_work(draft: ReplacementDraft) -> Work:
    selection, text, format_ = draft.selection, draft.text, draft.format
    key, policy = draft.key, draft.policy

    def work(session: EditingSession, check: CancelCheck) -> Answer:
        def ask(policy: FontPolicy) -> Answer:
            preview = session.preview(
                selection,
                text,
                format=format_,
                policy=policy,
                check_cancelled=check,
            )

            return Answer(
                key,
                preview,
                policy,
                lost_italic=preview.result.lost_italic,
            )

        try:
            return ask(policy)
        except EditRefusedError as error:
            if error.reasons != {EditRefusalReason.FONT_CHANGE_REQUIRED}:
                raise

        return ask(FontPolicy.ALLOW_SUBSTITUTE)

    return work


def _added_text_work(draft: AddedTextDraft, texts: list[NewText]) -> Work:
    page_id, value = draft.page.id, draft.value

    def work(session: EditingSession, check: CancelCheck) -> Answer:
        preview = session.preview_added_texts(
            page_id, texts, check_cancelled=check
        )

        return Answer(
            value,
            preview,
            lost_italic=session.measure_text(value).lost_italic,
        )

    return work


def _commit_replacement(draft: ReplacementDraft, policy: FontPolicy) -> Work:
    selection, text, format_ = draft.selection, draft.text, draft.format

    return lambda session, check: session.replace(
        selection,
        text,
        format=format_,
        policy=policy,
        check_cancelled=check,
    )


def _set_added(draft: AddedTextDraft, texts: list[NewText]) -> Work:
    page_id = draft.page.id

    return lambda session, check: session.set_added_texts(
        page_id, texts, check_cancelled=check
    )
