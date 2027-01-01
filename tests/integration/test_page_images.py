"""Sayfa görüntülerinin önbelleği, eskimesi ve dosya kilidi."""

import os
import time

import pytest
from editing_samples import text_page, write_document
from PySide6.QtCore import QSize
from PySide6.QtGui import QGuiApplication

from pdf_reme.application.editing.pages import RenderSource
from pdf_reme.presentation.editor import page_images
from pdf_reme.presentation.editor.page_images import PageImages

WAIT_SECONDS = 10
SIZE = QSize(120, 160)


@pytest.fixture(scope="module")
def application():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    return QGuiApplication.instance() or QGuiApplication([])


@pytest.fixture
def images(application):
    images = PageImages()
    yield images
    images.clear()


@pytest.fixture
def sources(tmp_path):
    path = write_document(
        tmp_path / "belge.pdf", *[text_page(f"Sayfa {n}") for n in range(3)]
    )

    return [RenderSource(path, index) for index in range(3)]


def wait(condition):
    end = time.monotonic() + WAIT_SECONDS

    while not condition():
        assert time.monotonic() < end
        QGuiApplication.processEvents()
        time.sleep(0.001)


def test_wanted_pages_are_drawn_in_the_given_order(images, sources):
    drawn = []
    images.image_ready.connect(drawn.append)

    images.want("pages", [(sources[index], SIZE) for index in (2, 0)])
    wait(lambda: len(drawn) == 2)

    assert drawn == [sources[2], sources[0]]
    assert images.find(sources[0], SIZE).size() == SIZE
    assert images.find(sources[1], SIZE) is None


def test_other_size_serves_until_the_exact_one_is_drawn(images, sources):
    images.want("pages", [(sources[0], SIZE)])
    wait(lambda: images.find(sources[0], SIZE))

    larger = SIZE * 2
    assert images.find(sources[0], larger).size() == SIZE

    images.want("pages", [(sources[0], larger)])
    wait(lambda: images.find(sources[0], larger).size() == larger)


def test_missing_file_is_reported_once_and_others_continue(
    images, sources, tmp_path
):
    lost = RenderSource(tmp_path / "yok.pdf", 0)
    failed = []
    images.failed.connect(failed.append)

    images.want("pages", [(lost, SIZE), (sources[0], SIZE)])
    wait(lambda: images.find(sources[0], SIZE))
    images.want("pages", [(lost, SIZE)])

    assert failed == [lost]
    assert images.is_broken(lost)


def test_held_file_is_drawn_after_others_and_released_at_the_end(
    images, sources
):
    images.hold(sources[1])
    images.want("pages", [(source, SIZE) for source in sources])
    wait(lambda: images.find(sources[2], SIZE))

    images.clear()

    # Windows, açık tutulan dosyanın silinmesine izin vermez.
    sources[0].path.unlink()
    assert images.find(sources[1], SIZE) is None


def test_cache_drops_the_oldest_unwanted_pictures(
    images, sources, monkeypatch
):
    one_picture = SIZE.width() * SIZE.height() * 4
    monkeypatch.setattr(page_images, "_CACHE_BYTES", one_picture)

    for source in sources[:2]:
        images.want("pages", [(source, SIZE)])
        wait(lambda source=source: images.find(source, SIZE))

    assert images.find(sources[0], SIZE) is None
    # İstenenler sınırı aşsa da kalır; yoksa sonsuza dek yeniden çizilirdi.
    images.want("pages", [(source, SIZE) for source in sources])
    wait(lambda: all(images.find(source, SIZE) for source in sources))


def test_very_large_page_is_drawn_within_the_pixel_limit(images, sources):
    huge = QSize(30_000, 40_000)

    images.want("pages", [(sources[0], huge)])
    wait(lambda: images.find(sources[0], huge))

    picture = images.find(sources[0], huge)
    assert picture.width() * picture.height() <= page_images._MAX_PIXELS


def test_an_undrawable_file_is_reported_and_never_loaded(
    images, sources, monkeypatch
):
    monkeypatch.setattr(page_images, "can_draw", lambda _: False)
    monkeypatch.setattr(page_images, "QPdfDocument", None)
    failed = []
    images.failed.connect(failed.append)
    images.want("pages", [(sources[0], SIZE)])
    images.hold(sources[1])

    assert failed == [sources[0]]
    assert images.is_broken(sources[0])
