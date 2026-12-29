"""Aynı düzenleme PDFium'un kendi API'siyle ve prototiple yapılır:

    python pdfium_comparison.py <pypdfium2 kurulu ortamın python.exe'si>"""

import subprocess
import sys
from pathlib import Path

import pikepdf
from editing_poc import fixtures
from editing_poc.engines import (
    display_boxes,
    image_difference,
    qt_text,
    render_qt,
)
from editing_poc.layout import find_text
from editing_poc.reader import read_page
from editing_poc.workflow import edit_text
from PIL import Image

_FOLDER = Path(__file__).with_name("evidence") / "PDFium"
_SCALE = 2.0
_NEW_TEXT = "Şişli Test"


def main(pdfium_python: Path) -> None:
    _FOLDER.mkdir(parents=True, exist_ok=True)

    for old in _FOLDER.iterdir():
        old.unlink()

    source = fixtures.build(_FOLDER / "source.pdf", fixtures.lossy_document)
    ours, theirs = _FOLDER / "prototype.pdf", _FOLDER / "pdfium.pdf"
    edit_text(source, ours, 0, fixtures.ORIGINAL_TEXT, _NEW_TEXT)
    answer = subprocess.run(
        [
            str(pdfium_python),
            str(Path(__file__).with_name("pdfium_edit.py")),
            str(source),
            str(theirs),
            fixtures.ORIGINAL_TEXT,
            _NEW_TEXT,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    print("PDFium'un döndürdüğü sonuç:", answer.stdout.strip())
    before = render_qt(source, 0, _SCALE)
    Image.fromarray(before).save(_FOLDER / "before.png")

    for path in (theirs, ours):
        with pikepdf.open(source) as pdf, pikepdf.open(path) as edited:
            page = read_page(pdf, 0)
            boxes = display_boxes(
                pdf.pages[0],
                find_text(page.glyphs, fixtures.ORIGINAL_TEXT)[0],
            ) + display_boxes(
                edited.pages[0],
                read_page(edited, 0).glyphs[: len(_NEW_TEXT)],
            )

        after = render_qt(path, 0, _SCALE)
        Image.fromarray(after).save(path.with_suffix(".png"))
        difference = image_difference(
            before, after, boxes, before.shape[0] / _SCALE
        )
        print(path.name, repr(qt_text(path, 0)), difference)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
