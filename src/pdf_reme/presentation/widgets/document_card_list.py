from bisect import bisect_right
from collections.abc import Callable
from itertools import pairwise

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QLabel, QScrollArea, QWidget

from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.presentation.widgets.document_card import DocumentCard

_SPACING = 10
_RIGHT_MARGIN = 4
# Son kartın gölgesi sığsın.
_BOTTOM_MARGIN = 24
# Görünen alanın altında ve üstünde hazır tutulan pay. Sekme tuşu bir sonraki
# karta geçebilsin diye en az bir kart boyundan büyük olmalıdır.
_PREPARED_MARGIN = 300


class DocumentCardList(QScrollArea):
    """Belge kartlarını yalnızca görünen kısım için oluşturan liste."""

    open_requested = Signal(str)
    selection_toggled = Signal(str, bool)
    favorite_toggled = Signal(str)
    trash_requested = Signal(str)
    restore_requested = Signal(str)
    delete_forever_requested = Signal(str)
    reveal_requested = Signal(str)

    def __init__(
        self,
        *,
        variant: str,
        meta_text: Callable[[Document], str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)

        self._variant = variant
        self._meta_text = meta_text

        self._documents: list[Document] = []
        # i. kartın üst kenarı; son öğe bir sonraki kartın geleceği yer.
        self._tops: list[int] = [0]
        self._cards: dict[int, DocumentCard] = {}

        self._selection_mode = False
        self._selected_ids: frozenset[str] = frozenset()

        self.setObjectName("dashboardScrollArea")
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        self._content = QWidget()
        self._content.setObjectName("dashboardContent")

        self._empty_label = QLabel(self._content)
        self._empty_label.setObjectName("dashboardEmptyText")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setWordWrap(True)

        self.setWidget(self._content)

        self.verticalScrollBar().valueChanged.connect(self._sync_cards)

    # ------------------------------------------------------------------
    # İçerik
    # ------------------------------------------------------------------

    @property
    def documents(self) -> list[Document]:
        return self._documents

    def set_documents(
        self, documents: list[Document], *, keep_position: bool
    ) -> None:
        """Kartları yeniden kurar.

        `keep_position` kaydırma konumunu ve klavye odağını korur; odaktaki
        belge listeden çıktıysa odak onun yerine gelen belgeye geçer.
        """
        focused = self._focused_part() if keep_position else None
        focused_id = self._documents[focused[0]].id if focused else ""
        position = self.verticalScrollBar().value() if keep_position else 0
        old_cards = list(self._cards.values())

        self._cards = {}
        self._documents = documents
        self._tops = [0]

        for document in documents:
            self._tops.append(
                self._tops[-1] + DocumentCard.height_for(document) + _SPACING
            )

        self._empty_label.setVisible(not documents)
        self._layout_content()
        self.verticalScrollBar().setValue(position)
        self._sync_cards()

        if focused is not None:
            self._restore_focus(focused_id, *focused)

        # Odak taşındıktan sonra silinirler; önce silinseydi Qt odağı
        # rastgele bir sonraki bileşene verip listeyi kaydırırdı.
        for card in old_cards:
            card.hide()
            card.deleteLater()

    def set_empty_text(self, text: str) -> None:
        self._empty_label.setText(text)
        self._layout_content()

    def set_selection_mode(self, enabled: bool) -> None:
        self._selection_mode = enabled

        for card in self._cards.values():
            card.set_selection_mode(enabled)

        self._fix_tab_order()

    def set_selected_ids(self, document_ids: set[str]) -> None:
        self._selected_ids = frozenset(document_ids)

        for card in self._cards.values():
            selected = card.document_id in self._selected_ids

            if card.is_selected != selected:
                card.set_selected(selected)

    def retranslate_ui(self) -> None:
        self.set_documents(self._documents, keep_position=True)

    def apply_theme(self) -> None:
        for card in self._cards.values():
            card.apply_theme()

    # ------------------------------------------------------------------
    # Yerleşim
    # ------------------------------------------------------------------

    def _layout_content(self) -> None:
        width = self.viewport().width() - _RIGHT_MARGIN

        if self._documents:
            height = self._tops[-1] - _SPACING + _BOTTOM_MARGIN
        else:
            height = self._empty_label.heightForWidth(width)
            self._empty_label.setGeometry(0, 0, width, height)

        self._content.setFixedHeight(height)

    def _prepared_range(self) -> range:
        if not self._documents or not self.isVisible():
            return range(0)

        top = self.verticalScrollBar().value() - _PREPARED_MARGIN
        bottom = top + self.viewport().height() + 2 * _PREPARED_MARGIN
        last = len(self._documents) - 1

        return range(
            max(bisect_right(self._tops, top) - 1, 0),
            min(bisect_right(self._tops, bottom) - 1, last) + 1,
        )

    def _sync_cards(self) -> None:
        prepared = self._prepared_range()
        focused = self._focused_index()

        for index in [*self._cards]:
            if index not in prepared and index != focused:
                self._cards.pop(index).deleteLater()

        missing = [index for index in prepared if index not in self._cards]

        for index in missing:
            self._cards[index] = self._create_card(index)

        if missing:
            self._fix_tab_order()

    def _create_card(self, index: int) -> DocumentCard:
        document = self._documents[index]
        card = DocumentCard(
            document,
            self._meta_text(document),
            variant=self._variant,
            parent=self._content,
        )

        card.open_requested.connect(self.open_requested)
        card.selection_toggled.connect(self.selection_toggled)
        card.favorite_toggled.connect(self.favorite_toggled)
        card.trash_requested.connect(self.trash_requested)
        card.restore_requested.connect(self.restore_requested)
        card.delete_forever_requested.connect(self.delete_forever_requested)
        card.reveal_requested.connect(self.reveal_requested)

        card.set_selection_mode(self._selection_mode)
        card.set_selected(document.id in self._selected_ids)

        self._place_card(index, card)
        card.show()

        return card

    def _place_card(self, index: int, card: DocumentCard) -> None:
        card.setGeometry(
            0,
            self._tops[index],
            self.viewport().width() - _RIGHT_MARGIN,
            card.height(),
        )

    def _fix_tab_order(self) -> None:
        # Kaydırdıkça oluşan kartlar sekme sırasının sonuna eklenir.
        parts = [
            part
            for index in sorted(self._cards)
            for part in self._cards[index].focus_targets()
        ]

        for first, second in pairwise(parts):
            QWidget.setTabOrder(first, second)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)

        self._layout_content()

        for index, card in self._cards.items():
            self._place_card(index, card)

        self._sync_cards()

    def showEvent(self, event) -> None:
        super().showEvent(event)

        self._sync_cards()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)

        # Boş liste metninin yüksekliği yazı tipine bağlıdır.
        if event.type() == QEvent.Type.StyleChange:
            self._layout_content()

    # ------------------------------------------------------------------
    # Klavye
    # ------------------------------------------------------------------

    def _focused_part(self) -> tuple[int, int] | None:
        """Odaktaki (kart sırası, kart içindeki parça sırası)."""
        focused = self.window().focusWidget()

        for index, card in self._cards.items():
            targets = card.focus_targets()

            if focused in targets:
                return index, targets.index(focused)

        return None

    def _focused_index(self) -> int | None:
        focused = self._focused_part()

        return None if focused is None else focused[0]

    def _restore_focus(self, document_id: str, index: int, part: int) -> None:
        same = [
            card
            for card in self._cards.values()
            if card.document_id == document_id
        ]
        card = (
            same[0]
            if same
            else self._cards.get(min(index, len(self._documents) - 1))
        )

        if card is not None:
            card.focus_part(part, Qt.FocusReason.OtherFocusReason)

    def _go_to_card(self, index: int, part: int) -> None:
        index = min(max(index, 0), len(self._documents) - 1)
        self.ensureVisible(0, self._tops[index], 0, 0)
        self.ensureVisible(0, self._tops[index + 1] - _SPACING, 0, 0)
        self._cards[index].focus_part(part, Qt.FocusReason.TabFocusReason)

    def keyPressEvent(self, event) -> None:
        focused = self._focused_part()

        if focused is None:
            super().keyPressEvent(event)
            return

        index, part = focused
        page = max(
            self.viewport().height()
            // DocumentCard.height_for(self._documents[index]),
            1,
        )
        target = {
            Qt.Key.Key_Up: index - 1,
            Qt.Key.Key_Down: index + 1,
            Qt.Key.Key_PageUp: index - page,
            Qt.Key.Key_PageDown: index + page,
            Qt.Key.Key_Home: 0,
            Qt.Key.Key_End: len(self._documents) - 1,
        }.get(event.key())

        if target is None:
            super().keyPressEvent(event)
            return

        self._go_to_card(target, part)
