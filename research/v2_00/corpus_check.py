"""Prototipin gerçek belgelerde sınanması (yalnızca okunur):

    python research/v2_00/corpus_check.py <derlem klasörü> <sonuç.json>

Derlem `scripts/fetch_corpus.py` ile indirilir. Her belgeden en çok üç
sayfada (1) harf yerleri QtPdf ile karşılaştırılır, (2) rastgele kelimeler
değiştirilip çıktı denetlenir. Çıktılar geçici klasörde üretilip silinir.

Sonuçtaki `:reaches_next`, yalnızca harf genişlikleriyle bakan eski kuraldır:
yeni metin aynı satırdaki sonraki harfin yerine giriyor. Çizime bakan
denetimin kararıyla karşılaştırmak için yazılır."""

import json
import random
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pikepdf
from editing_poc.checks import OutputMismatch, check_text_edit
from editing_poc.editing import (
    EditRefused,
    fixed_from,
    replace_text,
    save_edited,
)
from editing_poc.engines import display_boxes, image_difference, render_qt
from editing_poc.layout import text_lines
from editing_poc.matrices import apply, invert
from editing_poc.reader import Glyph, PageContent, read_page

from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.infrastructure.pdf.enhancement.page_geometry import PageFrame
from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

_PAGES = 3
_WORDS = 3
_SAMPLED_CHARACTERS = 150
_MIN_WORD = 4
_WORKERS = 8
_TURKISH_WORD = "Değişmiş"
_ROUNDING = 1.0
# Eski kuralda değme sayılmayan pay (yazı boyutu oranı).
_TOUCH = 0.02


def check_document(path: Path) -> dict:
    # Aynı belgede hep aynı sayfa ve kelimeler seçilir.
    choice = random.Random(path.name)
    result: dict = {"name": path.name, "edits": Counter(), "failed": []}
    counts: Counter = Counter()

    try:
        with pikepdf.open(path) as pdf:
            total = len(pdf.pages)
            pages = sorted(choice.sample(range(total), min(total, _PAGES)))

            for page in pages:
                started = time.perf_counter()
                content = read_page(pdf, page)
                counts["milliseconds"] += round(
                    (time.perf_counter() - started) * 1000
                )
                _count(counts, content)
                boxes = np.array(
                    [
                        (box.left, box.bottom, box.right, box.top)
                        for box in display_boxes(
                            pdf.pages[page], content.glyphs
                        )
                    ]
                )
                _compare(counts, path, page, content, boxes, choice)
                frame = PageFrame.of(pdf.pages[page])
                size = frame.width, frame.height
                _edit_words(
                    result, path, page, content, boxes, size, choice
                )
    except (pikepdf.PdfError, CompressionError, ValueError) as error:
        result["error"] = type(error).__name__

    return result | counts


def _count(counts: Counter, content: PageContent) -> None:
    counts["pages"] += 1
    counts["glyphs"] += len(content.glyphs)
    counts["editable"] += sum(not glyph.reasons for glyph in content.glyphs)
    counts.update(
        f"glyph:{reason.value}"
        for glyph in content.glyphs
        for reason in glyph.reasons
    )
    counts.update(f"page:{reason.value}" for reason in content.problems)


def _compare(
    counts: Counter,
    path: Path,
    page: int,
    content: PageContent,
    boxes: np.ndarray,
    choice: random.Random,
) -> None:
    """QtPdf'in rastgele karakterlerinin yerinde okuyucumuz aynı harfi
    görüyor mu?"""
    if not content.glyphs:
        return

    with open_document(path) as document:
        height = document.pagePointSize(page).height()
        end = document.getAllText(page).endIndex()

        for index in choice.sample(range(end), min(end, _SAMPLED_CHARACTERS)):
            selection = document.getSelectionAtIndex(page, index, 1)
            area, text = selection.boundingRectangle(), selection.text()

            if text.isspace() or not text or not area.width():
                continue

            x, y = area.center().x(), height - area.center().y()
            inside = np.flatnonzero(
                (boxes[:, 0] - _ROUNDING <= x)
                & (x <= boxes[:, 2] + _ROUNDING)
                & (boxes[:, 1] - _ROUNDING <= y)
                & (y <= boxes[:, 3] + _ROUNDING)
            )
            counts["sampled"] += 1

            if not inside.size:
                counts["sample_without_glyph"] += 1
            elif any(
                text in (content.glyphs[item].text or "") for item in inside
            ):
                counts["sample_same"] += 1
            elif all(content.glyphs[item].text is None for item in inside):
                counts["sample_unknown_text"] += 1
            else:
                counts["sample_different"] += 1


def _edit_words(
    result: dict,
    path: Path,
    page: int,
    content: PageContent,
    boxes: np.ndarray,
    size: tuple[float, float],
    choice: random.Random,
) -> None:
    # Kırpma alanının dışındaki kelime zaten görünmez.
    visible = {
        glyph
        for glyph, box in zip(content.glyphs, boxes)
        if (box[:2] >= 0).all() and (box[2:] <= size).all()
    }
    words = [
        (text, glyphs)
        for line in text_lines(content.glyphs)
        for text, glyphs in line.words
        if len(text) >= _MIN_WORD and text.isalpha() and visible.issuperset(glyphs)
    ]

    for text, glyphs in choice.sample(words, min(len(words), _WORDS)):
        for kind, new in (
            ("shorter", text[:-2]),
            ("same_letters", text[1:] + text[0]),
            ("longer", text + text[1:3]),
            ("turkish", _TURKISH_WORD),
        ):
            outcome = _edit(path, page, content, glyphs, new)
            result["edits"][f"{kind}:{outcome}"] += 1

            if not outcome.startswith(("done", "refused")):
                result["failed"].append([page, text, new, outcome])


def _edit(
    path: Path,
    page: int,
    content: PageContent,
    glyphs: tuple[Glyph, ...],
    text: str,
) -> str:
    # Bir harf birden çok karakter olabilir (fi birleşmesi).
    order = {glyph: index for index, glyph in enumerate(content.glyphs)}
    chosen = sorted(order[glyph] for glyph in dict.fromkeys(glyphs))
    current: dict = {}

    def change(pdf: pikepdf.Pdf) -> None:
        # Seçim, belgenin yeniden okunan modelinde aynı sıradadır.
        fresh = read_page(pdf, page)
        selection = [fresh.glyphs[index] for index in chosen]
        current.update(content=fresh, selection=selection)
        current["edit"] = replace_text(pdf, fresh, selection, text)
        current["reach"] = (
            ":reaches_next"
            if _reaches_next(fresh, selection, current["edit"].new_width)
            else ""
        )
        current["boxes"] = display_boxes(
            pdf.pages[page],
            [
                glyph
                for glyph in fresh.glyphs
                if any(glyph.show is item.show for item in selection)
            ],
        )

    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        output = Path(folder) / "output.pdf"

        try:
            save_edited(
                path,
                output,
                change,
                lambda candidate: check_text_edit(
                    path,
                    candidate,
                    page,
                    current["content"],
                    current["selection"],
                    text,
                ),
            )
        except EditRefused as error:
            return f"refused:{error.reason}"
        except CompressionError as error:
            return f"refused:{error.reason.value}"
        except OutputMismatch as error:
            return f"blocked:{error}{current['reach']}"

        return _drawn(path, output, page, current)


def _drawn(path: Path, output: Path, page: int, current: dict) -> str:
    """Değişen alanın dışında tek piksel oynamış mı?"""
    before, after = (render_qt(item, page, 1.0) for item in (path, output))

    with pikepdf.open(output) as pdf:
        fresh = read_page(pdf, page)
        shows = {
            glyph.show.instruction.index for glyph in current["selection"]
        }
        scope = current["selection"][0].show.scope
        depth = len(scope)
        new = [
            glyph
            for glyph in fresh.glyphs
            if glyph.show.scope[:depth] == scope
            and min(shows)
            <= glyph.show.instruction.index
            <= max(shows) + 2 * len(shows) + 4
        ]
        boxes = [*current["boxes"], *display_boxes(pdf.pages[page], new)]

    difference = image_difference(before, after, boxes, before.shape[0])

    if difference.changed_outside:
        return "changed_outside"

    if not difference.changed_inside:
        return "nothing_drawn"

    edit = current["edit"]
    font = "substitute" if edit.substitute_fonts else "original_font"

    return f"done:{font}{current['reach']}"


def _reaches_next(
    content: PageContent, selection: list[Glyph], new_width: float
) -> bool:
    first, show = selection[0], selection[0].show
    size = abs(show.state.size)
    in_show = [glyph for glyph in selection if glyph.show is show]
    first_fixed = fixed_from(in_show)
    # Aynı işlemdeki devam metni yeni metinle birlikte kayar.
    moves = {
        glyph
        for glyph in content.glyphs
        if glyph.show is show
        and glyph.place > first.place
        and glyph.element < first_fixed
    } - set(selection)
    tail = max((glyph.start + glyph.advance for glyph in moves), default=0.0)
    to_text = invert(show.matrix)

    def span(glyph: Glyph) -> tuple[float, float, float]:
        xs, ys = zip(*(apply(to_text, *point) for point in glyph.quad))

        return min(xs), min(ys), max(ys)

    old_end = max(apply(to_text, *point)[0] for point in selection[-1].quad)
    new_end = first.start + new_width

    if tail:
        new_end = tail + new_width - sum(item.advance for item in in_show)
        old_end = max(old_end, tail)

    _, low, high = span(first)

    return any(
        bottom <= (low + high) / 2 <= top
        and old_end - _TOUCH * size <= left < new_end - _TOUCH * size
        for glyph in content.glyphs
        if glyph not in moves and glyph not in selection
        for left, bottom, top in [span(glyph)]
    )


def main(corpus: Path, target: Path) -> None:
    # Uzun süren büyük belgeler önce: işçiler sonda boş beklemez.
    paths = sorted(
        corpus.glob("*.pdf"), key=lambda path: -path.stat().st_size
    )

    with ProcessPoolExecutor(_WORKERS) as pool:
        results = list(pool.map(check_document, paths))

    target.write_text(
        json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    total: Counter = Counter()

    for result in results:
        total.update(result["edits"])
        total.update(
            {
                key: value
                for key, value in result.items()
                if isinstance(value, int)
            }
        )

    for key, value in sorted(total.items()):
        print(f"{key}: {value}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
