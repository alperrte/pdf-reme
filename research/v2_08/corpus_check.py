"""V2-00 gerçek belge ölçümünün üretim motoruyla koşulması:

    PYTHONPATH=src python research/v2_08/corpus_check.py <derlem> <sonuç.json>

Aynı sayfa ve kelimeler seçilir; kelimeyi prototip okur, düzenlemeyi üretim
motoru yapar. Her düzenleme ayrı kaydedilir ve geri alınır. Kabul edilen
çıktıyı prototipin okuyucusu, QtPdf görüntüsü ve pypdf ayrıca denetler."""

import json
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).parents[1] / "v2_00"))

import corpus_check as prototype
import numpy as np
import pikepdf
from editing_poc.engines import display_boxes, pypdf_text
from editing_poc.reader import Glyph, PageContent

from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.application.editing.result import FontPolicy
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.domain.document.refusal import DocumentRefusedError
from pdf_reme.domain.document.selection import TextSelection
from pdf_reme.infrastructure.pdf.editing.pdf_document_editor import (
    PdfDocumentEditor,
)

_WORKERS = 8
_SAME_PLACE = 0.5


def check_document(path: Path) -> dict:
    timings: list[tuple[float, float]] = []

    try:
        with EditingSession(PdfDocumentEditor.open(path)) as session:
            prototype._edit = partial(_edit, session, timings)
            result = prototype.check_document(path)
    except (DocumentRefusedError, CompressionError) as error:
        return {
            "name": path.name,
            "edits": {},
            "error": str(getattr(error, "reason", error)),
        }

    return result | {"timings": timings}


def _edit(
    session: EditingSession,
    timings: list[tuple[float, float]],
    path: Path,
    page: int,
    content: PageContent,
    glyphs: tuple[Glyph, ...],
    text: str,
) -> str:
    chosen = list(dict.fromkeys(glyphs))
    selection = _same_letters(session, page, chosen)

    if selection is None:
        return "refused:not_the_same_letters"

    original = [(g.text, g.origin) for g in session.page(page).content.glyphs]

    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        output = Path(folder) / "output.pdf"
        started = time.perf_counter()

        try:
            edit = session.replace(
                selection, text, policy=FontPolicy.ALLOW_SUBSTITUTE
            )
            edited = time.perf_counter()
            session.save_as(output)
        except EditRefusedError as error:
            return "refused:" + "+".join(
                sorted(reason.value for reason in error.reasons)
            )

        timings.append((edited - started, time.perf_counter() - edited))
        session.undo()
        restored = session.page(page).content.glyphs

        if [(g.text, g.origin) for g in restored] != original:
            return "undo_differs"

        shows = {id(glyph.show) for glyph in chosen}

        with pikepdf.open(path) as pdf:
            boxes = display_boxes(
                pdf.pages[page],
                [glyph for glyph in content.glyphs if id(glyph.show) in shows],
            )

        outcome = prototype._drawn(
            path,
            output,
            page,
            {"selection": chosen, "boxes": boxes, "edit": edit, "reach": ""},
        )

        if outcome.startswith("done"):
            read = "".join(pypdf_text(output, page).split())
            outcome += "" if "".join(text.split()) in read else ":pypdf_differs"

        return outcome


def _same_letters(
    session: EditingSession, page: int, chosen: list[Glyph]
) -> TextSelection | None:
    """Prototipin seçtiği harflerin üretim okuyucusundaki karşılıkları."""
    glyphs = session.page(page).content.glyphs
    # Harf kutusunun yüksekliği iki okuyucuda farklı bulunabilir.
    origins = np.array([(g.origin.x, g.origin.y) for g in glyphs]).reshape(-1, 2)
    found = []

    for wanted in chosen:
        distance = np.abs(origins - wanted.origin).max(axis=1)
        near = [
            glyphs[index]
            for index in np.flatnonzero(distance <= _SAME_PLACE)
            if glyphs[index].text == wanted.text
        ]

        if len(near) != 1:
            return None

        found += near

    return TextSelection(tuple(found))


def main(corpus: Path, target: Path) -> None:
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

    for key, value in sorted(total.items()):
        print(f"{key}: {value}")

    timings = np.array(
        [pair for result in results for pair in result.get("timings", ())]
    )
    print("düzenleme, kayıt (s) ortanca:", np.median(timings, axis=0))
    print("düzenleme, kayıt (s) en çok:", timings.max(axis=0))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
