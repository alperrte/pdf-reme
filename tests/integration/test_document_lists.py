"""Kütüphane listeleri: tembel kartlar, klavye, arama, toplu işlemler, çöp.

Senaryolar geçici veri klasöründe, ayrı süreçte ve sentetik kayıtlarla koşar.
"""

import os
import subprocess
import sys
from pathlib import Path

from test_compression_gateway import PREAMBLE

SRC_DIR = Path(__file__).resolve().parents[2] / "src"

LIST_PREAMBLE = r"""
from datetime import datetime, timedelta

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest

from pdf_reme.infrastructure.database.repositories.document_repository import (
    SQLAlchemyDocumentRepository,
)
from pdf_reme.presentation import app_settings
from pdf_reme.presentation.pages.favorites_page import FavoritesPage
from pdf_reme.presentation.pages.library_page import LibraryPage
from pdf_reme.presentation.pages.settings_page import SettingsPage
from pdf_reme.presentation.pages.trash_page import TrashPage
from pdf_reme.presentation.widgets.app_dialog import AppDialog
from pdf_reme.presentation.widgets.document_card import DocumentCard
from pdf_reme.shared.clock import local_now

NEWEST = datetime(2026, 1, 1, 12)
language.set_language("tr")
messages = []
AppDialog.ask = staticmethod(lambda *args, **kwargs: True)
AppDialog.inform = staticmethod(
    lambda *args, **kwargs: messages.append(kwargs["body"])
)


def pump(condition=lambda: True, seconds=10):
    end = time.time() + seconds
    while True:
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if condition():
            return
        assert time.time() < end, "koşul oluşmadı"
        time.sleep(0.005)


def add_documents(names, kind="pdf", **fields):
    # İlk ad listenin en üstüne gelir.
    folder = data / "library" / "imported"
    folder.mkdir(parents=True, exist_ok=True)

    with gw._scope() as session:
        repository = SQLAlchemyDocumentRepository(session)
        documents = []

        for index, name in enumerate(names):
            path = folder / name
            if not path.exists():
                path.write_bytes(b"sentetik")
            documents.append(
                repository.add(
                    Document(
                        display_name=name,
                        stored_path=str(path),
                        original_path=str(path),
                        document_type=kind,
                        library_section="imported",
                        sha256="0" * 64,
                        file_size=8,
                        page_count=1,
                        is_favorite=False,
                        status="active",
                        created_at=NEWEST - timedelta(minutes=index),
                        **fields,
                    )
                )
            )

        return [document.id for document in documents]


def shown(page, height=600):
    page.resize(900, height)
    page.show()
    page.activateWindow()
    page.refresh()
    pump()
    return page


def cards(page):
    return page.findChildren(DocumentCard)


def names_on_screen(page):
    area = page._card_list.viewport()
    found = []
    for card in cards(page):
        top = card.mapTo(area, card.rect().topLeft()).y()
        if top < area.height() and top + card.height() > 0:
            found.append((top, card._display_name))
    return [name for _top, name in sorted(found)]


def card_of(page, name):
    (card,) = [card for card in cards(page) if card._display_name == name]
    return card


def names_in(page):
    return [document.display_name for document in page._card_list.documents]
"""


def _run(
    scenario: str, folder: Path, *, logs_errors: bool = False
) -> None:
    env = dict(os.environ)
    env.update(
        PDFREME_TEST_DATA=str(folder / "pdfreme_test"),
        PDF_REME_DATABASE_URL=(
            f"sqlite:///{(folder / 'pdfreme_test.db').as_posix()}"
        ),
        USERPROFILE=str(folder),
        HOME=str(folder),
        QT_QPA_PLATFORM="offscreen",
        PYTHONIOENCODING="utf-8",
        PYTHONPATH=str(SRC_DIR),
    )
    (folder / "pdfreme_test").mkdir()

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            PREAMBLE + LIST_PREAMBLE + scenario + "\nprint('SCENARIO OK')",
        ],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SCENARIO OK" in result.stdout
    # Qt yuvalarında yükselen hatalar süreci düşürmez; burada yakalanır.
    assert logs_errors or "Traceback" not in result.stderr, result.stderr


def test_cards_exist_only_around_the_visible_part(tmp_path):
    _run(
        r"""
names = [f"belge {index:03}.pdf" for index in range(300)]
add_documents(names)
page = shown(LibraryPage())
area = page._card_list
bar = area.verticalScrollBar()

assert names_in(page) == names
assert names_on_screen(page)[0] == names[0]
assert len(cards(page)) < 30

step = DocumentCard.height_for(area.documents[0]) + 10

for index in (1, 57, 150, 298):
    bar.setValue(index * step)
    pump()
    on_screen = names_on_screen(page)
    first = names.index(on_screen[0])
    assert on_screen == names[first:first + len(on_screen)]
    assert first == min(index, first)
    assert len(on_screen) >= area.viewport().height() // step
    assert len(cards(page)) < 30

bar.setValue(bar.maximum())
pump()
assert names_on_screen(page)[-1] == names[-1]

# Yenileme kaydırma konumunu korur, yeni arama başa döner.
position = 100 * step
bar.setValue(position)
page.refresh()
assert bar.value() == position
page._search_input.setText("belge")
assert bar.value() == 0

page._search_input.setText("yok böyle bir şey")
pump()
assert cards(page) == []
assert area._empty_label.isVisible()
assert area._empty_label.text() == translation("common.no_results")
""",
        tmp_path,
    )


def test_search_ignores_turkish_letter_case(tmp_path):
    _run(
        r"""
add_documents(["İSTANBUL Isparta.pdf", "istanbul ısparta.pdf", "Ankara.pdf"])
page = shown(LibraryPage())

for query in ("istanbul", "İSTANBUL", "ISTANBUL", "ısparta", "ISPARTA", "isparta"):
    page._search_input.setText(query)
    assert len(names_in(page)) == 2, query

page._search_input.setText("ankara")
assert names_in(page) == ["Ankara.pdf"]
page._search_input.setText("")
assert len(names_in(page)) == 3
""",
        tmp_path,
    )


def test_keyboard_reaches_and_opens_every_card(tmp_path):
    _run(
        r"""
names = [f"belge {index:03}.pdf" for index in range(60)]
ids = add_documents(names)
page = shown(LibraryPage())
opened = []
page.document_open_requested.connect(opened.append)


def focused_card():
    widget = page.focusWidget()
    while widget is not None and not isinstance(widget, DocumentCard):
        widget = widget.parentWidget()
    return widget._display_name if widget is not None else None


card_of(page, names[0]).setFocus(Qt.FocusReason.TabFocusReason)


def press(key):
    QTest.keyClick(page.focusWidget(), key)
    pump()


press(Qt.Key.Key_Return)
press(Qt.Key.Key_Down)
press(Qt.Key.Key_Space)
assert opened == ids[:2]

press(Qt.Key.Key_End)
assert focused_card() == names[-1]
assert names[-1] in names_on_screen(page)
press(Qt.Key.Key_PageUp)
assert focused_card() < names[-3]
press(Qt.Key.Key_Home)
press(Qt.Key.Key_Up)
assert focused_card() == names[0]

# Sekme sırası: kart ve üç düğmesi, sonra bir alttaki kart.
seen = []
for _ in range(4 * 30):
    if not seen or seen[-1] != focused_card():
        seen.append(focused_card())
    QTest.keyClick(page.focusWidget(), Qt.Key.Key_Tab)
    pump()
    current = focused_card()
    assert current in names_on_screen(page) or current is None, current
assert seen == names[:30]

# Odaktaki belge çöpe gidince odak yerine gelen karta geçer.
card = card_of(page, names[30])
assert focused_card() == names[30]
gw.move_to_trash(card.document_id)
page.refresh()
pump()
assert focused_card() == names[31]
""",
        tmp_path,
    )


def test_selection_covers_documents_without_a_card(tmp_path):
    _run(
        r"""
names = [f"belge {index:03}.pdf" for index in range(80)]
add_documents(names)
page = shown(LibraryPage())
page._selection_toggle.setChecked(True)
page._on_select_all_toggled(True)
assert len(page._selected_documents()) == 80

bar = page._card_list.verticalScrollBar()
bar.setValue(bar.maximum())
pump()
assert card_of(page, names[-1]).is_selected
card_of(page, names[-1])._selection_check.click()
assert len(page._selected_documents()) == 79

assert page._handle_bulk_action("favorite", page._selected_documents())
assert len(gw.fetch_favorites()) == 79

favorites = shown(FavoritesPage())
favorites._selection_toggle.setChecked(True)
favorites._on_select_all_toggled(True)
favorites._on_bulk_action_triggered("trash")
pump()
assert names_in(favorites) == []
assert len(gw.fetch_trashed()) == 79
page.refresh()
assert names_in(page) == [names[-1]]
assert not messages
""",
        tmp_path,
    )


def test_emptying_trash_reports_files_that_could_not_be_deleted(tmp_path):
    _run(
        r"""
ids = add_documents([f"belge {index}.pdf" for index in range(4)])
for document_id in ids:
    gw.move_to_trash(document_id)

unlink = Path.unlink


def locked_unlink(path, *args, **kwargs):
    if path.name == "belge 2.pdf":
        raise PermissionError("dosya kilitli")
    unlink(path, *args, **kwargs)


Path.unlink = locked_unlink
page = shown(TrashPage())
page._clear_button.click()
assert names_in(page) == ["belge 2.pdf"]
assert messages == [
    translation("trash.delete_forever_bulk_failed_body").format(
        failed=1, total=4
    )
]

settings = SettingsPage()
settings.refresh()
settings._on_clear_trash()
assert settings._storage_status.text() == translation(
    "trash.delete_forever_bulk_failed_body"
).format(failed=1, total=1)

Path.unlink = unlink
settings._on_clear_trash()
assert settings._storage_status.text() == translation(
    "settings.clear_trash_done"
).format(count=1)
assert gw.fetch_trashed() == []
assert list((data / "trash").rglob("*.pdf")) == []
""",
        tmp_path,
        logs_errors=True,
    )


def test_expired_trash_is_deleted_at_startup(tmp_path):
    _run(
        r"""
from pdf_reme import __main__ as program

old, recent = add_documents(["eski.pdf", "yeni.pdf"])
now = local_now()

with gw._scope() as session:
    service = gw._trash_service(session)
    service.move_to_trash(old).deleted_at = now - timedelta(days=200)
    service.move_to_trash(recent).deleted_at = now - timedelta(days=29)


def trashed():
    return {document.display_name for document in gw.fetch_trashed()}


# Güncelleyen kullanıcının birikmiş çöpü ilk açılışta silinmez.
program.load_backend()
assert trashed() == {"eski.pdf", "yeni.pdf"}

QSettings().setValue(
    "trash/retention_start", (now - timedelta(days=31)).isoformat()
)
program.load_backend()
assert trashed() == {"yeni.pdf"}
assert [path.name for path in (data / "trash").rglob("*.pdf")] == ["yeni.pdf"]


def broken():
    raise RuntimeError("temizlik aksadı")


# Temizlik hatası uygulamanın açılmasını engellemez.
gw.delete_expired_trash = broken
program.load_backend()
""",
        tmp_path,
        logs_errors=True,
    )


def test_image_thumbnails_load_in_the_background(tmp_path):
    _run(
        r"""
from PySide6.QtWidgets import QLabel

from pdf_reme.presentation.thumbnails import show_image_thumbnail
from pdf_reme.presentation.widgets import task_runner

picture = files / "resim.png"
Image.new("RGB", (900, 300), (200, 30, 30)).save(picture)
broken = files / "bozuk.png"
broken.write_bytes(b"\x89PNG bozuk")

label, deleted, unreadable = QLabel(), QLabel(), QLabel("simge")
assert not show_image_thumbnail(label, picture, 64, 12)
assert not show_image_thumbnail(deleted, picture, 64, 12)
assert not show_image_thumbnail(unreadable, broken, 64, 12)
deleted.deleteLater()
pump(lambda: not label.pixmap().isNull())
assert (label.pixmap().width(), label.pixmap().height()) == (64, 64)
color = label.pixmap().toImage().pixelColor(32, 32)
assert color.red() > 180 and color.green() < 60

# İkinci istek önbellekten hemen gelir; dosya değişince yeniden okunur.
again = QLabel()
assert show_image_thumbnail(again, picture, 64, 12)
Image.new("RGB", (300, 300), (20, 200, 20)).save(picture)
os.utime(picture, (1, 1))
assert not show_image_thumbnail(again, picture, 64, 12)
pump(lambda: again.pixmap().toImage().pixelColor(32, 32).green() > 180)

assert not show_image_thumbnail(QLabel(), files / "yok.png", 64, 12)
task_runner.wait_for_abandoned_tasks()
pump()
assert unreadable.text() == "simge"
""",
        tmp_path,
    )
