"""Bütün ekranlarda denetimlerin ekran okuyucu adı (issue #18).

Ana pencere sentetik belgelerle doldurulur; görünen her denetimin adı, Qt'nin
ekran okuyuculara verdiği erişilebilirlik arayüzünden iki dilde okunur.
"""

from test_merge_page_selection import _run

SCENARIO = r"""
from PySide6.QtCore import QEvent, QSettings
from PySide6.QtGui import QAccessible
from PySide6.QtWidgets import QAbstractButton, QScrollBar, QWidget

QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(
    QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(data / "ini")
)
app.setOrganizationName("PDF-REME-TEST")
app.setApplicationName("PDF-REME-TEST")
assert Path(QSettings().fileName()).is_relative_to(data / "ini")

from pdf_reme.presentation import app_settings
from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.widgets.encrypted_pdf_password_dialog import (
    EncryptedPdfPasswordDialog,
)
from pdf_reme.presentation.widgets.pdf_page_select_dialog import (
    PdfPageSelectDialog,
)
from pdf_reme.presentation.windows.main_window import (
    PAGE_CLASSES,
    MainWindow,
)

app_settings.set_language_animation(False)
app_settings.set_auto_update_check(False)
language = get_language_manager()

first, second = make_pdf("Bütçe.pdf"), make_pdf("Rapor.pdf")
kept, trashed = make_pdf("Kalan.pdf"), make_pdf("Silinen.pdf")
Path(kept).write_bytes(Path(kept).read_bytes() + b"%1")
Path(trashed).write_bytes(Path(trashed).read_bytes() + b"%2")
backend_gateway.import_documents([kept, trashed])

for document in backend_gateway.fetch_library_documents():
    if document.display_name.startswith("Kalan"):
        backend_gateway.toggle_favorite(document.id)
    else:
        backend_gateway.move_to_trash(document.id)


def name(widget):
    interface = QAccessible.queryAccessibleInterface(widget)
    return interface.text(QAccessible.Text.Name)


def controls(root):
    # Yenilenen listelerin eski satırları burada gerçekten silinir.
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    for widget in root.findChildren(QWidget):
        if isinstance(widget, QScrollBar) or not widget.isVisibleTo(root):
            continue
        if widget.objectName().startswith("qt_"):
            continue
        if (
            isinstance(widget, QAbstractButton)
            or widget.focusPolicy() != Qt.FocusPolicy.NoFocus
        ):
            yield widget


def check(root, where):
    found = list(controls(root))
    assert found, where
    nameless = [
        (type(w).__name__, w.objectName(), type(w.parent()).__name__)
        for w in found
        if not name(w).strip()
    ]
    assert not nameless, (where, nameless)
    return [name(w) for w in found]


def collect():
    names = {"sidebar": check(window.sidebar, "sidebar")}
    for key in PAGE_CLASSES:
        page = window._page(key)
        window.show_page(key)
        pump(30)
        names[key] = check(page, key)
    for key in ("library", "trash"):
        page = window._page(key)
        page._selection_toggle.click()
        names[key + "-select"] = check(page, key + "-select")
        page._selection_toggle.click()
    for dialog in (
        PdfPageSelectDialog(
            None, path=first, target_page_count=2, selected_page=1
        ),
        EncryptedPdfPasswordDialog(None, path=first, file_name="Bütçe.pdf"),
    ):
        key = type(dialog).__name__
        names[key] = check(dialog, key)
        dialog.deleteLater()
    return names


window = MainWindow()
window.resize(1360, 860)
window.show()

for key in ("merge", "convert"):
    window._page(key)._add_paths([first, second])
for key in ("split", "compress", "enhance", "bates", "security"):
    window._page(key)._add_paths([first])
window._page("edit")._open_source(first)
window._page("viewer").load_document(first, "Bütçe.pdf")
pump(500)

language.set_language("tr")
turkish = collect()

assert "Yukarı taşı: Rapor.pdf" in turkish["merge"]
assert "Listeden çıkar: Bütçe.pdf" in turkish["compress"]
assert "Listeden çıkar: Rapor.pdf" in turkish["convert"]
assert any(n.endswith(": Kalan.pdf") for n in turkish["library"])
assert any(n.endswith(": Silinen.pdf") for n in turkish["trash"])
assert {"Türkçe", "English", "Temayı değiştir"} <= set(turkish["sidebar"])

language.set_language("en")
pump(100)
english = collect()

assert "Move up: Rapor.pdf" in english["merge"]
assert "Remove from list: Bütçe.pdf" in english["compress"]
assert window.sidebar._flag_buttons["en"].isChecked()
assert not window.sidebar._flag_buttons["tr"].isChecked()

# Dil değişince eski dilde ad kalmaz; ortak olanlar iki dilde aynı yazılır.
common = {"Türkçe", "English", "PDF", "Word", "Excel", "PowerPoint"}
for key in ("sidebar", "merge", "compress", "edit", "viewer", "library"):
    left = {
        n
        for n in set(turkish[key]) & set(english[key])
        if n not in common and any(c in "çğıöşüÇĞİÖŞÜ" for c in n)
    }
    assert left <= {"Bütçe.pdf", "Rapor.pdf", "Kalan.pdf"}, (key, left)

window.close()
print("SCENARIO OK")
"""


def test_every_visible_control_has_a_translated_name(tmp_path):
    _run(SCENARIO, tmp_path)
