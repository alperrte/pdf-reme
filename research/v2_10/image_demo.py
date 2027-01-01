"""Görsel düzenlemenin uçtan uca gösterimi:

    PYTHONPATH=src python research/v2_10/image_demo.py <klasör> [gerçek.pdf ...]

Her işlemi üretim motoruyla yapıp ayrı belgeye kaydeder; çıktıları QtPdf ve
Windows.Data.Pdf ile yeniden açıp karşılaştırır. Klasör zaten varsa hiçbir
şey yazmaz."""

import hashlib
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_ROOT = Path(__file__).parents[2]
sys.path[:0] = [str(_ROOT / "research/v2_08"), str(_ROOT / "scripts")]

from demo import _Demo, find, open_session
from editing_poc.engines import qt_text, render_qt
from PySide6.QtGui import QFontDatabase, QGuiApplication
from screenshot_samples import (
    _badge,
    _landscape,
    build_field_report,
)

from pdf_reme.application.editing.image_layout import (
    FitMode,
    centered,
    flipped,
    free_shift,
    moved,
    replaced,
    rotated,
    turned,
    with_crop_window,
    with_size,
)
from pdf_reme.application.editing.images import (
    ExportMode,
    ImageChange,
    ImagePlacement,
    ImageSelection,
)
from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.domain.document.geometry import Box, Matrix, Point

_COVER, _PHOTO, _BADGE, _LOGO = range(4)
_EMPTY = Point(300, 105)


class _Images:
    """Bir belgenin görsellerini değiştirir ve değişen alanları söyler."""

    def __init__(self, session: EditingSession, folder: Path) -> None:
        self._session = session
        self._folder = folder

    def selection(self, page: int, index: int) -> ImageSelection:
        page_id = self._session.order[page]

        return ImageSelection(self._session.page(page_id).content.page, index)

    def placement(self, page: int, index: int) -> ImagePlacement:
        page_id = self._session.order[page]

        return self._session.page(page_id).images[index].placement

    def change(
        self,
        page: int,
        index: int,
        place: Callable[[ImagePlacement], ImagePlacement] | None,
        file: str | None = None,
    ) -> list[Box]:
        old = self.placement(page, index)
        new = place and place(old)
        image = file and self._session.load_image(self._folder / file)
        self._session.change_image(
            self.selection(page, index),
            new and ImageChange(new, image or None),
        )

        return [part.outline.bounds for part in (old, new) if part]

    def insert(self, page: int, file: str, width: float, center: Point):
        image = self._session.load_image(self._folder / file)
        size = width, width * image.height / image.width
        place = centered(size, center)
        self._session.insert_image(self._session.order[page], image, place)

        return [place.outline.bounds]

    def duplicate(self, page: int, index: int) -> list[Box]:
        copy = self._session.copy_image(self.selection(page, index))
        analyzed = self._session.page(self._session.order[page])
        box = copy.placement.outline.bounds
        taken = [
            *(image.placement.outline.bounds for image in analyzed.images),
            *(line.box for line in analyzed.layout.lines),
        ]
        shift = free_shift(
            box, analyzed.content.geometry.visible_box, taken, 12
        )
        place = moved(copy.placement, shift.x, shift.y)
        self._session.insert_image(self._session.order[page], copy, place)

        return [place.outline.bounds]


def _operations() -> dict[str, tuple[int, Callable[[_Images], list[Box]]]]:
    window = Box(0.2, 0.1, 0.85, 0.8)

    return {
        "02-image-inserted": (
            0,
            lambda it: it.insert(0, "damga.png", 120, _EMPTY),
        ),
        "03-image-replaced": (
            1,
            lambda it: it.change(
                1,
                1,
                lambda old: replaced(old, (1800, 1200), FitMode.FIT),
                "foto.jpg",
            ),
        ),
        "04-image-deleted": (0, lambda it: it.change(0, _BADGE, None)),
        "05-image-moved": (
            0,
            lambda it: it.change(0, _BADGE, lambda old: moved(old, -90, 55)),
        ),
        "06-image-resized": (
            0,
            lambda it: it.change(
                0, _PHOTO, lambda old: with_size(old, 150, 99.75)
            ),
        ),
        "07-image-rotated": (
            0,
            lambda it: it.change(0, _BADGE, lambda old: rotated(old, 18)),
        ),
        "08-image-cropped": (
            0,
            lambda it: it.change(
                0, _PHOTO, lambda old: with_crop_window(old, window)
            ),
        ),
        "09-image-flipped": (
            0,
            lambda it: it.change(
                0, _COVER, lambda old: flipped(old, is_horizontal=True)
            ),
        ),
        "10-image-duplicated": (0, lambda it: it.duplicate(0, _BADGE)),
        "11-shared-image-example": (
            1,
            lambda it: it.change(1, 3, lambda old: turned(moved(old, -50, 0), 2)),
        ),
    }


def _single_operations(demo: _Demo, original: Path, inputs: Path) -> None:
    for name, (page, work) in _operations().items():
        output = demo.folder / f"{name}.pdf"

        with open_session(original) as session:
            boxes = work(_Images(session, inputs))
            session.save_as(output)

        demo.compare(original, output, boxes, page=page)
        others = [other for other in range(3) if other != page]
        demo.check(
            f"{name}: öteki sayfaların görüntüsü ve bütün metin aynı",
            all(
                (render_qt(original, n, 1) == render_qt(output, n, 1)).all()
                for n in others
            )
            and _texts(original) == _texts(output),
        )


def _texts(path: Path, pages: int = 3) -> list[str]:
    return [qt_text(path, page) for page in range(pages)]


def _mixed(demo: _Demo, original: Path, inputs: Path) -> None:
    """Metin, görsel ve sayfa işlemleri tek geçmişte."""
    with open_session(original) as session:
        images = _Images(session, inputs)
        steps = [
            lambda: session.replace(
                find(session, "Vadi Koruma Projesi"),
                "Vadi Onarım Projesi",
                policy=FontPolicy.ALLOW_SUBSTITUTE,
            ),
            lambda: images.change(0, _BADGE, lambda old: moved(old, -90, 55)),
            lambda: session.rotate_pages([session.order[2]], 90),
            lambda: images.insert(0, "damga.png", 110, Point(470, 130)),
            lambda: images.change(
                0, _PHOTO, lambda old: with_size(old, 150, 99.75)
            ),
            lambda: session.delete(find(session, "durumu")),
            lambda: images.change(
                0,
                _COVER,
                lambda old: with_crop_window(old, Box(0.05, 0.1, 0.95, 0.9)),
            ),
            lambda: session.duplicate_pages([session.order[1]]),
            lambda: images.change(
                2,
                0,
                lambda old: replaced(old, (1800, 1200), FitMode.FIT),
                "foto.jpg",
            ),
            lambda: session.delete_pages([session.order[3]]),
        ]
        states = [_state(session)]

        for step in steps:
            step()
            states.append(_state(session))

        demo.check("12: on işlem uygulandı", len(set(states)) == len(states))
        session.save_as(demo.folder / "12-mixed-editing.pdf")
        undone = [session.undo() and _state(session) for _ in steps]
        demo.check("13: geri alma her adımı döndürdü", undone == states[-2::-1])
        session.save_as(demo.folder / "13-undo-restored.pdf")
        redone = [session.redo() and _state(session) for _ in steps]
        demo.check("14: yineleme her adımı geri getirdi", redone == states[1:])
        session.save_as(demo.folder / "14-redo-applied.pdf")

    demo.check(
        "13: kaydedilen belge özgünüyle aynı görünüyor",
        _looks_same(original, demo.folder / "13-undo-restored.pdf"),
    )
    demo.check(
        "14: kaydedilen belge 12 ile aynı görünüyor",
        _looks_same(
            demo.folder / "12-mixed-editing.pdf",
            demo.folder / "14-redo-applied.pdf",
        ),
    )


def _state(session: EditingSession) -> tuple:
    return tuple(
        (
            tuple(image.placement for image in page.images),
            tuple(
                image.occurrence.resource.object_id for image in page.images
            ),
            tuple(glyph.text for glyph in page.content.glyphs),
            page.content.geometry.rotation,
        )
        for page in map(session.page, session.order)
    )


def _looks_same(first: Path, second: Path) -> bool:
    return _texts(first) == _texts(second) and all(
        (render_qt(first, page, 1) == render_qt(second, page, 1)).all()
        for page in range(3)
    )


def _refusals(demo: _Demo, original: Path, inputs: Path) -> list[dict]:
    """Güvenli ret örnekleri; hiçbiri belgeyi değiştirmez."""
    requests = {
        "Logo başlığın üstüne taşınır": lambda it: it.change(
            0, _LOGO, lambda old: moved(old, -380, 0)
        ),
        "Fotoğraf öteki fotoğrafın üstüne taşınır": lambda it: it.change(
            1, 0, lambda old: moved(old, 200, 0)
        ),
        "Görsel sayfanın dışına taşınır": lambda it: it.change(
            0, _BADGE, lambda old: moved(old, 150, 0)
        ),
        "Görselin eni sıfıra indirilir": lambda it: it.change(
            0,
            _BADGE,
            lambda old: ImagePlacement(
                old.matrix @ Matrix(0, 0, 0, 1, 0, 0), old.crop
            ),
        ),
    }
    answers = []

    with open_session(original) as session:
        images = _Images(session, inputs)

        for name, request in requests.items():
            try:
                request(images)
                reasons = []
            except EditRefusedError as error:
                reasons = sorted(reason.value for reason in error.reasons)

            answers.append({"istek": name, "ret": reasons})

        demo.check(
            "Güvensiz istekler reddedildi, belge değişmedi",
            all(answer["ret"] for answer in answers)
            and not session.has_unsaved_changes,
        )

    return answers


def _exports(demo: _Demo, folder: Path) -> None:
    with open_session(folder / "08-image-cropped.pdf") as session:
        images = _Images(session, folder)

        for mode, name in (
            (ExportMode.ORIGINAL, "08-disa-aktarma-ozgun.jpg"),
            (ExportMode.VISIBLE, "08-disa-aktarma-gorunen.png"),
        ):
            session.export_image(images.selection(0, _PHOTO), mode, folder / name)
            demo.check(f"Dışa aktarıldı: {name}", (folder / name).is_file())


def _edit_real(demo: _Demo, path: Path) -> None:
    """Gerçek belgede, silinebilen ilk büyük görsel küçültülür."""
    digest = _digest(path)
    output = demo.folder / f"15-{path.stem}-sonra.pdf"

    with open_session(path) as session:
        images = _Images(session, path.parent)

        for page, page_id in enumerate(session.order):
            for index, image in enumerate(session.page(page_id).images):
                box = image.placement.outline.bounds

                if min(box.right - box.left, box.top - box.bottom) < 80:
                    continue

                try:
                    images.change(page, index, lambda old: in_half(old))
                except EditRefusedError:
                    continue

                geometry = session.page(page_id).content.geometry
                session.save_as(output)
                demo.compare(
                    path,
                    output,
                    [box.transformed(geometry.to_display).bounds],
                    page=page,
                )
                demo.check(
                    f"Gerçek belge: {path.name}, sayfa {page + 1}",
                    _digest(path) == digest,
                )
                return

    demo.check(f"Gerçek belge: {path.name}", False)


def in_half(placement: ImagePlacement) -> ImagePlacement:
    box = placement.outline.bounds
    center = Point((box.left + box.right) / 2, (box.bottom + box.top) / 2)

    return ImagePlacement(
        placement.matrix
        @ Matrix.translation(-center.x, -center.y)
        @ Matrix(0.5, 0, 0, 0.5, center.x, center.y),
        placement.crop,
    )


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(folder: Path, documents: list[Path]) -> bool:
    folder.mkdir(parents=True)
    inputs = folder / "girdiler"
    inputs.mkdir()
    _landscape(8).save(inputs / "foto.jpg", quality=92)
    _badge("TASLAK").save(str(inputs / "damga.png"))
    original = folder / "01-original.pdf"
    build_field_report(original, "tr")
    digest = _digest(original)
    demo = _Demo(folder)

    _single_operations(demo, original, inputs)
    _mixed(demo, original, inputs)
    refusals = _refusals(demo, original, inputs)
    _exports(demo, folder)

    for path in documents:
        _edit_real(demo, path)

    demo.check("Kaynak belge değişmedi", _digest(original) == digest)
    report = {"kontroller": demo.checks, "güvenli ret örnekleri": refusals}
    (folder / "sonuclar.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return all(demo.checks.values())


if __name__ == "__main__":
    application = QGuiApplication([])

    for font in (_ROOT / "src/pdf_reme/resources/fonts").rglob("*.ttf"):
        QFontDatabase.addApplicationFont(str(font))

    sys.exit(not run(Path(sys.argv[1]), [Path(name) for name in sys.argv[2:]]))
