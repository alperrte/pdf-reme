"""Seçili veya yazılmakta olan metnin görünmez metin kutusu.

Klavye, pano, giriş yöntemi, metin içi geri alma ve ekran okuyucu desteği
buradan gelir; yazı, imleç ve seçim tuvalde çizilir."""

from PySide6.QtCore import QEvent, QMimeData, Qt, Signal
from PySide6.QtGui import QKeyEvent, QKeySequence, QTextCursor
from PySide6.QtWidgets import QFrame, QPlainTextEdit, QWidget

from pdf_reme.presentation.editor import clipboard
from pdf_reme.presentation.widgets.focus_ring import DRAWS_OWN_FOCUS

# Yanlışlıkla yapıştırılan uzun bir belge arayüzü kilitlemesin.
MAX_LENGTH = 5_000
_ENTER_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter)
_DELETE_KEYS = (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)
_STEPS = {
    Qt.Key.Key_Left: -1,
    Qt.Key.Key_Right: 1,
}
# Yazmaya başlanmadan bunlar belgenin kısayollarıdır.
_DOCUMENT_KEYS = (
    QKeySequence.StandardKey.Undo,
    QKeySequence.StandardKey.Redo,
    QKeySequence.StandardKey.Copy,
    QKeySequence.StandardKey.Cut,
    QKeySequence.StandardKey.Paste,
    QKeySequence.StandardKey.SelectAll,
)


class TextInput(QPlainTextEdit):
    # Kullanıcı metni değiştirdi.
    edited = Signal(str)
    caret_changed = Signal()
    start_requested = Signal()
    commit_requested = Signal()
    cancel_requested = Signal()
    delete_requested = Signal()
    # Önceki (-1) veya sonraki (1) sözcük.
    step_requested = Signal(int)
    # Seçim bir sözcük geriye (-1) veya ileriye (1) uzar ya da kısalır.
    extend_requested = Signal(int)
    # Yapıştırılanın olduğu gibi alınamamasının nedeni: metin anahtarı.
    paste_reduced = Signal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)

        self.setObjectName("editorTextInput")
        self.setProperty(DRAWS_OWN_FOCUS, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.viewport().setAutoFillBackground(False)
        self.setTabChangesFocus(True)
        self.setReadOnly(True)

        self._is_holding = False
        self._is_drafting = False
        self._is_multiline = False
        self._is_loading = False

        self.textChanged.connect(self._on_text_changed)
        self.cursorPositionChanged.connect(self._on_caret_changed)
        self.selectionChanged.connect(self._on_caret_changed)

    @property
    def caret(self) -> tuple[int, int]:
        """Seçimin başladığı yer ve imlecin yeri."""
        cursor = self.textCursor()

        return cursor.anchor(), cursor.position()

    @property
    def is_drafting(self) -> bool:
        """Metin yazılıyor mu? Seçim, motor onu anlamadan da değişebilir."""
        return self._is_drafting

    def hold(self, text: str, *, is_editable: bool = True) -> None:
        """Seçili metin: yazılan ilk harf onun yerine geçer."""
        self._load(text, multiline=False)
        self.selectAll()
        self.setReadOnly(not is_editable)
        self._is_holding = True
        self._is_drafting = False

    def begin(self, text: str, *, multiline: bool) -> None:
        self._load(text, multiline=multiline)
        self.moveCursor(QTextCursor.MoveOperation.End)
        self._is_drafting = True

    def resume(self) -> None:
        """Seçili metni sonundan düzenlemeye geçer."""
        self._is_drafting = True
        self.moveCursor(QTextCursor.MoveOperation.End)

    def release(self) -> None:
        self._load("", multiline=False)
        self.setReadOnly(True)
        self._is_holding = False
        self._is_drafting = False

    def place_caret(self, position: int, *, extend: bool) -> None:
        cursor = self.textCursor()
        cursor.setPosition(
            min(position, len(self.toPlainText())),
            QTextCursor.MoveMode.KeepAnchor
            if extend
            else QTextCursor.MoveMode.MoveAnchor,
        )
        self.setTextCursor(cursor)

    def select_word(self, position: int) -> None:
        self.place_caret(position, extend=False)
        cursor = self.textCursor()
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        self.setTextCursor(cursor)

    def event(self, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and not self._is_drafting
            and any(event.matches(key) for key in _DOCUMENT_KEYS)
        ):
            event.ignore()
            return False

        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        has_control = bool(
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
        )

        if key == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
        elif self._is_drafting:
            if key in _ENTER_KEYS and (has_control or not self._is_multiline):
                self.commit_requested.emit()
            else:
                super().keyPressEvent(event)
        elif not self._is_holding or key == Qt.Key.Key_Space:
            event.ignore()
        elif key in _ENTER_KEYS:
            self.start_requested.emit()
        elif key in _DELETE_KEYS:
            self.delete_requested.emit()
        elif key in _STEPS:
            is_extending = (
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            )
            signal = (
                self.extend_requested if is_extending else self.step_requested
            )
            signal.emit(_STEPS[key])
        elif (
            not self.isReadOnly()
            and event.text().isprintable()
            and event.text()
        ):
            super().keyPressEvent(event)
        else:
            # Kaydırma tuşları tuvalindir.
            event.ignore()

    def insertFromMimeData(self, source: QMimeData) -> None:
        text = clipboard.plain_text(source).expandtabs()

        if not text:
            self.paste_reduced.emit("edit.notice.paste_only_text")
            return

        if not self._is_multiline:
            text = " ".join(text.split("\n")).strip()

        if not text:
            return

        taken = len(self.textCursor().selectedText())
        room = max(0, MAX_LENGTH - len(self.toPlainText()) + taken)
        self.insertPlainText(text[:room])

        if len(text) > room:
            self.paste_reduced.emit("edit.notice.paste_cut_short")
        elif clipboard.is_styled(source):
            self.paste_reduced.emit("edit.notice.pasted_plain")

    def paintEvent(self, _event: object) -> None:
        """Yazıyı tuval çizer."""

    def _load(self, text: str, *, multiline: bool) -> None:
        self._is_loading = True
        self.setReadOnly(False)
        self._is_multiline = multiline
        # Bu metnin geri alma geçmişi önceki metninkinden ayrıdır.
        self.setPlainText(text)
        self._is_loading = False

    def _on_text_changed(self) -> None:
        if self._is_loading:
            return

        self._is_drafting = True
        self.edited.emit(self.toPlainText())

    def _on_caret_changed(self) -> None:
        if not self._is_loading:
            self.caret_changed.emit()
