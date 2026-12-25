from datetime import datetime, timezone

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAccessible

from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.presentation.widgets.pdf_picker_dialog import (
    PdfPickerDialog,
)


@pytest.mark.parametrize("multi", (False, True))
def test_row_exposes_document_name_to_screen_readers(qtbot, multi):
    names = ("Bütçe.pdf", "Rapor.pdf")
    dialog = PdfPickerDialog(
        None,
        documents=[
            Document(
                display_name=name,
                stored_path=name,
                document_type="pdf",
                file_size=2048,
                created_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
            )
            for name in names
        ],
        title="Başlık",
        body="Gövde",
        multi=multi,
    )
    qtbot.addWidget(dialog)
    rows = QAccessible.queryAccessibleInterface(dialog._list)
    texts = [
        rows.child(index).text(QAccessible.Text.Name)
        for index in range(rows.childCount())
    ]

    assert len(texts) == len(names)

    for name, text in zip(names, texts):
        # Ad ve "tarih • boyut" ayrıntısı birlikte okunur.
        assert text.startswith(f"{name}, ")
        assert len(text) > len(f"{name}, ")

    # Görünen metni satırın widget'ı çizer; öğe ayrıca metin çizmez.
    assert not dialog._list.item(0).data(Qt.ItemDataRole.DisplayRole)


def test_rows_are_built_only_when_they_scroll_into_view(qtbot):
    dialog = PdfPickerDialog(
        None,
        documents=[
            Document(
                display_name=f"{index}.pdf",
                stored_path=f"{index}.pdf",
                document_type="pdf",
                file_size=2048,
                created_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
            )
            for index in range(500)
        ],
        title="Başlık",
        body="Gövde",
        multi=True,
    )
    qtbot.addWidget(dialog)
    dialog.show()

    rows = dialog._list
    scroll_bar = rows.verticalScrollBar()

    def built():
        return {
            index
            for index in range(rows.count())
            if rows.itemWidget(rows.item(index)) is not None
        }

    def visible():
        area = rows.viewport().rect()

        return {
            index
            for index in range(rows.count())
            if rows.visualItemRect(rows.item(index)).intersects(area)
        }

    assert visible() <= built()
    assert len(built()) < 10

    # Görünmeyen satırın seçimi, satır oluşunca yerini bulur.
    rows.item(499).setSelected(True)

    for position in (1, 65, 66, 4321, scroll_bar.maximum()):
        scroll_bar.setValue(position)
        assert visible() <= built(), position

    assert len(built()) < 40
    assert dialog._row_checks["499.pdf"].isChecked()
    assert not dialog._row_checks["498.pdf"].isChecked()


def test_short_list_fits_without_scrolling(qtbot):
    dialog = PdfPickerDialog(
        None,
        documents=[
            Document(
                display_name=f"{index}.pdf",
                stored_path=f"{index}.pdf",
                document_type="pdf",
                file_size=2048,
                created_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
            )
            for index in range(3)
        ],
        title="Başlık",
        body="Gövde",
    )
    qtbot.addWidget(dialog)
    dialog.show()

    assert dialog._list.verticalScrollBar().maximum() == 0
