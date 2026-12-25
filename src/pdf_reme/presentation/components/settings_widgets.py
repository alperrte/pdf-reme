"""Ayar panellerinin ortak denetimleri."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)


class Slider(QSlider):
    """Sayfa kaydırılırken tekerlek değeri değiştirmez."""

    def __init__(self, minimum: int, maximum: int) -> None:
        super().__init__(Qt.Orientation.Horizontal)

        self.setObjectName("opSlider")
        self.setRange(minimum, maximum)
        # Sol uçtan dolgu, iki yönlü (±) aralıkta yanıltır.
        self.setProperty("filled", minimum >= 0)
        self.setPageStep(max(1, (maximum - minimum) // 10))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def wheelEvent(self, event) -> None:
        event.ignore()


class SliderRow(QWidget):
    """Başlık, anlık değer ve kaydırıcı."""

    changed = Signal()

    def __init__(self, minimum: int, maximum: int) -> None:
        super().__init__()

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)

        self.caption = QLabel()
        self.caption.setObjectName("opFieldLabel")

        self.value_label = QLabel()
        self.value_label.setObjectName("opHint")

        header = QHBoxLayout()
        header.addWidget(self.caption, 1)
        header.addWidget(self.value_label)

        self.slider = Slider(minimum, maximum)
        self.slider.valueChanged.connect(self._on_changed)
        self.caption.setBuddy(self.slider)

        column.addLayout(header)
        column.addWidget(self.slider)

        self.value_label.setText(str(self.slider.value()))

    def value(self) -> int:
        return self.slider.value()

    def set_value(self, value: int) -> None:
        """Değişiklik sinyali vermez."""
        self.slider.blockSignals(True)
        self.slider.setValue(value)
        self.slider.blockSignals(False)
        self.value_label.setText(str(value))

    def set_title(self, title: str) -> None:
        self.caption.setText(title)
        self.slider.setAccessibleName(title)

    def _on_changed(self, value: int) -> None:
        self.value_label.setText(str(value))
        self.changed.emit()


class ChoiceGrid(QWidget):
    """Metinleri kesilmesin diye ızgaraya dizilen tek seçimli düğmeler."""

    chosen = Signal(str)

    def __init__(self, keys: tuple[str, ...], columns: int) -> None:
        super().__init__()

        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)

        group = QButtonGroup(self)
        self.buttons: dict[str, QPushButton] = {}

        for index, key in enumerate(keys):
            button = QPushButton()
            button.setObjectName("opSegment")
            button.setProperty("segmentPosition", "single")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, choice=key: self.chosen.emit(choice)
            )
            group.addButton(button)
            grid.addWidget(button, index // columns, index % columns)
            self.buttons[key] = button

        self.set_value(keys[0])

    def value(self) -> str:
        return next(
            key for key, button in self.buttons.items() if button.isChecked()
        )

    def set_value(self, key: str) -> None:
        self.buttons[key].setChecked(True)


def checked_key(buttons: dict[str, QPushButton]) -> str:
    return next(key for key, button in buttons.items() if button.isChecked())


def hint_label(object_name: str = "opHint") -> QLabel:
    label = QLabel()
    label.setObjectName(object_name)
    label.setWordWrap(True)

    return label


def settings_card() -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("opCard")

    layout = QVBoxLayout(card)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(12)

    return card, layout
