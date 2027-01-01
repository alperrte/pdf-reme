"""Görsel işlemlerinin gerçek belgelerde denenmesi:

    PYTHONPATH=src python research/v2_10/image_corpus.py <derlem> <sonuç.json>

Her belgeden örnek görseller seçilir; her işlem ayrı kaydedilir ve geri
alınır. Çıktıyı motorun kendi denetiminden ayrı olarak QtPdf ve
Windows.Data.Pdf görüntüsü, pypdf metni ve öbür sayfaların ham içeriği
denetler. Taşınan ve çevrilen görsel, eski görüntüsüyle karşılaştırılır."""

import hashlib
import json
import os
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from io import BytesIO
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(_ROOT / "research/v2_00"))

import numpy as np
import pikepdf
from editing_poc.engines import (
    image_difference,
    pypdf_text,
    render_qt,
    render_windows,
    windows_renderer_available,
)
from PIL import Image, ImageDraw
from PySide6.QtGui import QGuiApplication

from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.application.editing.image_layout import (
    FitMode,
    centered,
    flipped,
    frame_of,
    moved,
    replaced,
    sides,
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
from pdf_reme.application.editing.refusal import (
    CONFIRMABLE_REASONS,
    EditRefusedError,
)
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.domain.document.geometry import Box, Point
from pdf_reme.domain.document.refusal import DocumentRefusedError
from pdf_reme.infrastructure.pdf.editing.pdf_document_editor import (
    PdfDocumentEditor,
)

_WORKERS = 8
_MAX_PAGES = 20
_IMAGES_PER_DOCUMENT = 4
_MIN_SIDE = 12
_MOVE = 24
_LONG_SIDE = 1100
_WINDOWS_WIDTH = 900
# Aynı resmin iki çiziminin ortalama renk farkı, 0-255.
_SAME_PICTURE = 14
_PICTURE_SIZE = 48, 48
# Tek renkli, örtülü veya sayfa dışındaki görselin işlemi sayfada görünmez.
_UNSEEN = "nothing_changed"


@dataclass
class Trial:
    """Bir işlemin yeni yeri ve eski görüntüden beklenen yeni görüntü."""

    change: Callable[[ImagePlacement], ImagePlacement]
    expected: Callable[[np.ndarray], np.ndarray] | None = None


_CHANGES = {
    "move": Trial(lambda old: old, lambda picture: picture),
    "resize": Trial(
        lambda old: with_size(
            old, *(side * 0.6 for side in _size(old))
        ),
        lambda picture: picture,
    ),
    "rotate": Trial(
        lambda old: turned(old, 2), lambda picture: picture[::-1, ::-1]
    ),
    "flip": Trial(
        lambda old: flipped(old, is_horizontal=True),
        lambda picture: picture[:, ::-1],
    ),
    "crop": Trial(
        lambda old: with_crop_window(old, Box(0.25, 0.25, 0.75, 0.75))
    ),
}


@dataclass
class Result:
    name: str
    images: int = 0
    shared: int = 0
    outcomes: list[dict] = field(default_factory=list)
    error: str = ""


def _size(placement: ImagePlacement) -> tuple[float, float]:
    return sides(frame_of(placement))


def _new_picture() -> bytes:
    """Her yerde tanınabilen, dört köşesi ayrı renk resim."""
    image = Image.new("RGB", (400, 300), (30, 90, 160))
    draw = ImageDraw.Draw(image)
    draw.rectangle((200, 0, 400, 150), fill=(220, 120, 40))
    draw.rectangle((0, 150, 200, 300), fill=(40, 150, 90))
    draw.rectangle((200, 150, 400, 300), fill=(200, 200, 60))
    data = BytesIO()
    image.save(data, "PNG")

    return data.getvalue()


class _Checker:
    def __init__(self, path: Path, folder: Path) -> None:
        self.path = path
        self.folder = folder
        self.digest = _digest(path)
        self.pages = _raw_pages(path)
        self._text: dict[int, str] = {}
        self._old: dict[int, np.ndarray] = {}
        # Windows denetimi belge sonunda topluca yapılır.
        self.pending: list[tuple[dict, Path, int, list[Box], float]] = []

    def check(
        self, output: Path, page: int, boxes: list[Box], height: float
    ) -> list[str]:
        """Boş liste: beklenmeyen hiçbir şey yok."""
        faults = []
        old, new = self.before(page), self.render(output, page)
        difference = image_difference(old, new, boxes, height)

        if difference.changed_outside:
            faults.append(f"qt_outside:{difference.changed_outside}")

        if _letters(output, page) != self.text(page):
            faults.append("text_changed")

        after = _raw_pages(output)
        others = [
            number
            for number, raw in enumerate(after)
            if number != page and raw != self.pages[number]
        ]

        if len(after) != len(self.pages) or others:
            faults.append(f"other_pages:{others}")

        if _digest(self.path) != self.digest:
            faults.append("source_changed")

        if not (difference.changed_inside or faults):
            faults.append(_UNSEEN)

        return faults

    def before(self, page: int) -> np.ndarray:
        if page not in self._old:
            self._old = {page: self.render(self.path, page)}

        return self._old[page]

    def text(self, page: int) -> str:
        if page not in self._text:
            self._text[page] = _letters(self.path, page)

        return self._text[page]

    def render(self, path: Path, page: int) -> np.ndarray:
        with pikepdf.open(self.path) as pdf:
            box = [float(value) for value in pdf.pages[page].cropbox]

        side = max(abs(box[2] - box[0]), abs(box[3] - box[1]))

        return render_qt(path, page, _LONG_SIDE / side)[..., :3]

    def _windows_alone(self, path: Path, page: int) -> np.ndarray:
        single = self.folder / "single.pdf"

        with pikepdf.new() as target, pikepdf.open(path) as source:
            target.pages.append(source.pages[page])
            target.save(single)

        return render_windows(single, _WINDOWS_WIDTH)[0]

    def check_windows(self) -> None:
        """Düzenlenen sayfalar tek belgede toplanıp bir kez çizilir."""
        if not self.pending or not windows_renderer_available():
            return

        joined = self.folder / "windows.pdf"

        with pikepdf.new() as target, pikepdf.open(self.path) as source:
            for _outcome, output, page, _boxes, _height in self.pending:
                with pikepdf.open(output) as edited:
                    target.pages.append(source.pages[page])
                    target.pages.append(edited.pages[page])

            target.save(joined)

        pages = render_windows(joined, _WINDOWS_WIDTH)

        for number, (outcome, output, page, boxes, height) in enumerate(
            self.pending
        ):
            old, new = pages[2 * number], pages[2 * number + 1]
            difference = image_difference(old, new, boxes, height)

            if difference.changed_outside:
                # Windows, çok sayfalı belgede aynı sayfayı bazen birkaç
                # piksel farklı çizer. Karar tek sayfalık çizimindir.
                old = self._windows_alone(self.path, page)
                new = self._windows_alone(output, page)
                difference = image_difference(old, new, boxes, height)

            outcome["windows"] = [
                difference.changed_inside,
                difference.changed_outside,
            ]


def _raw_pages(path: Path) -> list[str]:
    """Sayfa başına içerik ve görsel verisinin özeti."""
    found = []

    with pikepdf.open(path) as pdf:
        for page in pdf.pages:
            digest = hashlib.sha256()
            contents = page.obj.get("/Contents")
            streams = (
                [contents]
                if isinstance(contents, pikepdf.Stream)
                else list(contents or ())
            )

            images = [image for _name, image in sorted(page.images.items())]

            for stream in (*streams, *images):
                digest.update(_data(stream))

            found.append(digest.hexdigest())

    return found


def _data(stream: pikepdf.Stream) -> bytes:
    """Kaydederken eski sıkıştırmalar yenilenir; bayt değil içerik aynıdır."""
    try:
        return stream.read_bytes()
    except pikepdf.PdfError:
        return stream.read_raw_bytes()


def _letters(path: Path, page: int) -> str:
    """pypdf satır sonlarını çizim komutlarının arasına göre koyar."""
    return "".join(pypdf_text(path, page).split())


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_document(path: Path) -> dict:
    QGuiApplication.instance() or QGuiApplication([])
    result = Result(path.name)
    started = time.perf_counter()

    try:
        with (
            TemporaryDirectory(prefix="pdf-reme-v2-") as folder,
            EditingSession(PdfDocumentEditor.open(path)) as session,
        ):
            checker = _Checker(path, Path(folder))

            for page, index in _sample(session, result):
                _try_image(session, checker, page, index, result.outcomes)

            checker.check_windows()
    except (DocumentRefusedError, CompressionError) as error:
        result.error = str(getattr(error, "reason", error))

    return vars(result) | {"seconds": round(time.perf_counter() - started, 1)}


def _sample(session: EditingSession, result: Result) -> list[tuple[int, int]]:
    """Değişik türden görseller: her türün önce ilki seçilir."""
    kinds = defaultdict(list)
    uses = Counter()

    for page, page_id in enumerate(islice(session.order, _MAX_PAGES)):
        for index, image in enumerate(session.page(page_id).images):
            occurrence = image.occurrence
            result.images += 1

            if occurrence.resource is not None:
                uses[occurrence.resource.object_id] += 1

            if min(_size_of(image.placement)) < _MIN_SIDE:
                continue

            kinds[
                len(occurrence.source.form_path),
                occurrence.resource is None,
                occurrence.is_clipped,
                occurrence.is_blended,
                occurrence.has_soft_mask_state,
                occurrence.matrix.b != 0,
            ].append((page, index))

    result.shared = sum(count > 1 for count in uses.values())
    chosen: list[tuple[int, int]] = []
    groups = list(kinds.values())

    while len(chosen) < _IMAGES_PER_DOCUMENT and any(groups):
        for group in groups:
            if group and len(chosen) < _IMAGES_PER_DOCUMENT:
                # Grubun başından ve ortasından sırayla.
                chosen.append(group.pop(0 if len(chosen) % 2 else len(group) // 2))

    return chosen


def _size_of(placement: ImagePlacement) -> tuple[float, float]:
    box = placement.outline.bounds

    return box.width, box.height


def _try_image(
    session: EditingSession,
    checker: _Checker,
    page: int,
    index: int,
    outcomes: list[dict],
) -> None:
    page_id = session.order[page]
    content = session.page(page_id)
    geometry = content.content.geometry
    height = geometry.display_size[1]
    image = content.images[index]
    old = image.placement
    new_image = session.load_image(_new_picture())

    def selection() -> ImageSelection:
        return ImageSelection(session.page(page_id).content.page, index)

    def area(placement: ImagePlacement) -> Box:
        return placement.outline.transformed(geometry.to_display).bounds

    def record(operation: str, **values: object) -> dict:
        outcome = {
            "operation": operation,
            "page": page + 1,
            "image": index,
            **values,
        }
        outcomes.append(outcome)

        return outcome

    def attempt(
        operation: str,
        run: Callable[[bool], None],
        places: list[ImagePlacement],
        expected: np.ndarray | None = None,
    ) -> None:
        confirmed = False

        try:
            try:
                run(False)
            except EditRefusedError as error:
                if not error.reasons <= CONFIRMABLE_REASONS:
                    raise

                confirmed = True
                run(True)

            output = checker.folder / f"{len(outcomes)}.pdf"
            session.save_as(output)
        except EditRefusedError as error:
            reasons = sorted(reason.value for reason in error.reasons)
            record(operation, outcome="refused", reasons=reasons)

            return

        boxes = [area(place) for place in places]
        faults = checker.check(output, page, boxes, height)
        outcome = record(
            operation,
            outcome=(
                "unseen"
                if faults == [_UNSEEN]
                else "fail" if faults else "pass"
            ),
            faults=faults,
            confirmed=confirmed,
        )

        if expected is not None:
            after = checker.render(output, page)
            outcome["picture"] = _distance(
                expected, _patch(after, boxes[-1], height)
            )

        session.undo()
        restored = session.page(page_id).images

        if [one.placement for one in restored] != [
            one.placement for one in content.images
        ]:
            outcome["outcome"] = "fail"
            faults.append("undo_differs")

        checker.pending.append((outcome, output, page, boxes, height))

    description = session.describe_image(selection())
    record(
        "select",
        outcome="pass",
        refusals={
            action.value: sorted(reason.value for reason in reasons)
            for action, reasons in description.refusals.items()
            if reasons
        },
        kind={
            "form_depth": len(image.occurrence.source.form_path),
            "inline": image.occurrence.resource is None,
            "clipped": image.occurrence.is_clipped,
            "blended": image.occurrence.is_blended,
            "format": description.format.value,
            "transparent": description.has_transparency,
            "shared": description.is_shared,
        },
    )
    before = _patch(checker.before(page), area(old), height)

    for operation, trial in _CHANGES.items():
        new = trial.change(old)

        if operation == "move":
            new = _nudged(old, geometry.visible_box)

        attempt(
            operation,
            lambda allows, new=new: session.change_image(
                selection(), ImageChange(new), allows_covering=allows
            ),
            [old, new],
            trial.expected and trial.expected(before),
        )

    picture = np.asarray(Image.open(BytesIO(_new_picture())))
    turn = geometry.rotation // 90
    new = replaced(old, (new_image.width, new_image.height), FitMode.STRETCH)
    attempt(
        "replace",
        lambda allows: session.change_image(
            selection(), ImageChange(new, new_image), allows_covering=allows
        ),
        [old, new],
        picture if not turn else None,
    )
    attempt(
        "delete",
        lambda allows: session.change_image(
            selection(), None, allows_covering=allows
        ),
        [old],
    )
    visible = geometry.visible_box
    center = Point(
        (visible.left + visible.right) / 2, (visible.bottom + visible.top) / 2
    )
    place = centered((80, 60), center)
    attempt(
        "insert",
        lambda allows: session.insert_image(
            page_id, new_image, place, allows_covering=allows
        ),
        [place],
        picture if not turn else None,
    )

    def duplicate(allows: bool) -> None:
        copy = session.copy_image(selection())
        session.insert_image(
            page_id, copy, _nudged(copy.placement, visible),
            allows_covering=allows,
        )

    attempt("duplicate", duplicate, [_nudged(old, visible)], before)

    for mode in ExportMode:
        target = checker.folder / f"export-{len(outcomes)}.png"

        try:
            session.export_image(selection(), mode, target)
        except EditRefusedError as error:
            reasons = sorted(reason.value for reason in error.reasons)
            record(f"export_{mode.value}", outcome="refused", reasons=reasons)
            continue

        with Image.open(target) as exported:
            size = exported.size
            page_color = Image.new("RGBA", size, "white")
            page_color.alpha_composite(exported.convert("RGBA"))

        is_right = mode is ExportMode.VISIBLE or size == (
            description.width,
            description.height,
        )
        outcome = record(
            f"export_{mode.value}", outcome="pass" if is_right else "fail"
        )

        if mode is ExportMode.VISIBLE and not turn:
            outcome["picture"] = _distance(
                before, np.asarray(page_color.convert("RGB"))
            )


def _nudged(placement: ImagePlacement, page: Box) -> ImagePlacement:
    """Sayfanın ortasına doğru küçük bir adım."""
    box = placement.outline.bounds
    x = (page.left + page.right - box.left - box.right) / 2
    y = (page.bottom + page.top - box.bottom - box.top) / 2

    return moved(
        placement, float(np.copysign(_MOVE, x)), float(np.copysign(_MOVE, y))
    )


def _patch(pixels: np.ndarray, box: Box, height: float) -> np.ndarray:
    scale = pixels.shape[0] / height
    left, right = (
        min(max(0, round(x * scale)), pixels.shape[1])
        for x in (box.left, box.right)
    )
    top, bottom = (
        min(max(0, round((height - y) * scale)), pixels.shape[0])
        for y in (box.top, box.bottom)
    )

    return pixels[top:bottom, left:right]


def _distance(first: np.ndarray, second: np.ndarray) -> float | None:
    """İki resmin küçültülmüş hallerinin ortalama renk farkı."""
    if not first.size or not second.size:
        return None

    small = [
        np.asarray(
            Image.fromarray(np.ascontiguousarray(pixels)).resize(
                _PICTURE_SIZE, Image.Resampling.BOX
            ),
            dtype=float,
        )
        for pixels in (first, second)
    ]

    return round(float(np.abs(small[0] - small[1]).mean()), 1)


def main(corpus: Path, target: Path) -> None:
    paths = sorted(
        corpus.glob("*.pdf"), key=lambda path: -path.stat().st_size
    )

    with ProcessPoolExecutor(_WORKERS) as pool:
        results = list(pool.map(check_document, paths))

    target.write_text(
        json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    summarize(results)


def summarize(results: list[dict]) -> None:
    table = defaultdict(Counter)
    reasons = Counter()

    for result in results:
        if result["error"]:
            print("açılmadı:", result["name"], result["error"])

        for one in result["outcomes"]:
            where = f"{result['name']} s{one['page']} g{one['image']}"
            row = table[one["operation"]]
            row[one["outcome"]] += 1
            row["confirmed"] += one.get("confirmed", False)
            reasons.update(
                (one["operation"], reason) for reason in one.get("reasons", ())
            )
            outside = one.get("windows", (0, 0))[1]

            if one.get("faults") or outside:
                print("İNCELE", where, one["operation"], one.get("faults"),
                      "windows dışarıda:", outside)
            elif (one.get("picture") or 0) > _SAME_PICTURE:
                print("resim farklı", where, one["operation"], one["picture"])

    for operation, row in table.items():
        print(operation, dict(row))

    for key, count in sorted(reasons.items()):
        print(*key, count)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
