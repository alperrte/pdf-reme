from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QWidget


class FlowLayout(QLayout):
    """Yan yana dizer, sığmayanı alt satıra geçirir.

    Hepsi tek satıra sığıyorsa `trailing_from` sırasından sonrası sağa yaslanır.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        spacing: int = 10,
        trailing_from: int | None = None,
    ) -> None:
        super().__init__(parent)

        self._items: list[QLayoutItem] = []
        self._trailing_from = trailing_from
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        margins = self.contentsMargins()
        rows = self._rows(width - margins.left() - margins.right())
        heights = [self._row_height(row) for row in rows]

        return (
            margins.top()
            + margins.bottom()
            + sum(heights)
            + self.spacing() * max(0, len(heights) - 1)
        )

    def sizeHint(self) -> QSize:
        sizes = [item.sizeHint() for item in self._items if not item.isEmpty()]
        margins = self.contentsMargins()

        return QSize(
            self._row_width([item for item in self._items if not item.isEmpty()])
            + margins.left()
            + margins.right(),
            max((size.height() for size in sizes), default=0)
            + margins.top()
            + margins.bottom(),
        )

    def minimumSize(self) -> QSize:
        size = QSize()

        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())

        margins = self.contentsMargins()

        return size + QSize(
            margins.left() + margins.right(), margins.top() + margins.bottom()
        )

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)

        area = rect.marginsRemoved(self.contentsMargins())
        rows = self._rows(area.width())
        trailing = self._trailing_item() if len(rows) == 1 else None
        top = area.top()

        for row in rows:
            height = self._row_height(row)
            left = area.left()

            for item in row:
                size = item.sizeHint()

                if item is trailing:
                    left += area.width() - self._row_width(row)

                item.setGeometry(
                    QRect(
                        left,
                        top + (height - size.height()) // 2,
                        min(size.width(), area.width()),
                        size.height(),
                    )
                )
                left += size.width() + self.spacing()

            top += height + self.spacing()

    def _trailing_item(self) -> QLayoutItem | None:
        if self._trailing_from is None:
            return None

        return next(
            (
                item
                for item in self._items[self._trailing_from :]
                if not item.isEmpty()
            ),
            None,
        )

    def _rows(self, width: int) -> list[list[QLayoutItem]]:
        rows: list[list[QLayoutItem]] = []
        used = 0

        for item in self._items:
            if item.isEmpty():
                continue

            item_width = item.sizeHint().width()

            if rows and used + self.spacing() + item_width <= width:
                rows[-1].append(item)
                used += self.spacing() + item_width
            else:
                rows.append([item])
                used = item_width

        return rows

    def _row_width(self, row: list[QLayoutItem]) -> int:
        return sum(item.sizeHint().width() for item in row) + self.spacing() * max(
            0, len(row) - 1
        )

    @staticmethod
    def _row_height(row: list[QLayoutItem]) -> int:
        return max(item.sizeHint().height() for item in row)
