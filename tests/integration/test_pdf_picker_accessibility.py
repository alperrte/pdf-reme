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
