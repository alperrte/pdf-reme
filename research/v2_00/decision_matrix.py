"""Doğru cevabı kurulurken bilinen sentetik düzenlemelerle karar ölçümü.

    python decision_matrix.py

Yeni metnin nerede biteceği, engelsiz sayfadaki görüntüsünden ölçülür; engel
oradan belirli bir uzaklığa konur. Harfe binen engelde düzenleme yanlış,
harften uzaktakinde doğrudur. Düzenleyicinin kendi ölçüleri kullanılmaz."""

import math
import sys
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from itertools import cycle, product
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from editing_poc import fixtures
from editing_poc.checks import OutputMismatch
from editing_poc.editing import EditRefused
from editing_poc.engines import render_qt
from editing_poc.workflow import edit_text
from pikepdf import Array, Dictionary, Name, Pdf

_WORKERS = 8
_SIZE = 20
_START = (150, 420)
# Satırın, engelin kapladığı yüksekliği (taban çizgisine göre).
_LOW, _HIGH = -6, 18
_MEASURE_SCALE = 4.0
OLD = "Hesap"
# "substitute" olanlar yedek fontla yazılır.
NEW = {
    "short": "Hes",
    "same": "Hasep",
    "long": "Hesap numarasi",
    "substitute": "Hesap özeti ışığı",
    "substitute_same": "Şişli",
}
_LONGER = ("long", "substitute")
# Harfin bittiği yerden engelin başladığı yere, yazı boyutu oranıyla.
_HITS = (-1.2, -0.6, -0.35)
_CLEAR = (0.4, 1.0, 3.0)
_TEXT_ANGLES = (0, 30, 90)
_PAGE_ANGLES = (0, 90, 180, 270)


@dataclass(frozen=True)
class Case:
    kind: str
    new: str
    content: bytes
    is_safe: bool
    rotate: int = 0

    def build(self, pdf: Pdf) -> None:
        page = fixtures.add_page(
            pdf,
            self.content,
            (600, 840),
            Font=Dictionary(F1=fixtures.core_font()),
            XObject=Dictionary(Im1=fixtures.checker_image(pdf, (200, 30, 30))),
        )
        page.obj.Rotate = self.rotate

        if self.kind == "annotation":
            left = float(self.content.rpartition(b"%")[2])
            page.obj.Annots = Array([_note(pdf, left)])


def _note(pdf: Pdf, left: float) -> Dictionary:
    look = pdf.make_stream(
        b"1 1 0 rg 0 0 90 24 re f",
        Type=Name.XObject,
        Subtype=Name.Form,
        BBox=Array([0, 0, 90, 24]),
    )
    bottom = _START[1] + _LOW

    return Dictionary(
        Type=Name.Annot,
        Subtype=Name.FreeText,
        Rect=Array([left, bottom, left + 90, bottom + 24]),
        AP=Dictionary(N=look),
    )


def _text(text: str = OLD, x: float = 0, y: float = 0) -> bytes:
    return b"0 g BT /F1 %d Tf %.3f %.3f Td (%s) Tj ET " % (
        _SIZE,
        _START[0] + x,
        _START[1] + y,
        text.encode(),
    )


@lru_cache
def ink_end(new: str) -> float:
    """Engelsiz sayfada yeni metnin son boyalı sütunu, `_START`a göre."""
    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        source, output = Path(folder) / "a.pdf", Path(folder) / "b.pdf"
        fixtures.build(source, Case("free", new, _text(), True).build)
        edit_text(source, output, 0, OLD, new)
        image = render_qt(output, 0, _MEASURE_SCALE)

    columns = np.flatnonzero((image.min(axis=2) < 128).any(axis=0))

    return float(columns.max() + 1) / _MEASURE_SCALE - _START[0]


# Her engel: sol kenarı verilir (`_START`a göre), eski metinle birlikte sayfa.


def _box(paint: bytes) -> Callable[[float], bytes]:
    def draw(x: float) -> bytes:
        return b"q %s %.3f %d 90 %d re f Q " % (
            paint,
            _START[0] + x,
            _START[1] + _LOW,
            _HIGH - _LOW,
        )

    return draw


def _rule(x: float) -> bytes:
    left, y = _START[0] + x, _START[1]

    return b"q 0.6 G 1 w %.3f %d m %.3f %d l S Q " % (
        left, y - 100, left, y + 100
    )


def _image(x: float) -> bytes:
    return b"q 60 0 0 %d %.3f %d cm /Im1 Do Q " % (
        _HIGH - _LOW, _START[0] + x, _START[1] + _LOW
    )


def _clip(x: float) -> bytes:
    return b"q %d %d %.3f 60 re W n %sQ " % (
        _START[0] - 5, _START[1] - 20, x + 5, _text()
    )


def _triangle(x: float) -> bytes:
    """Sağ kenarı eğik kırpma: satırın ortasında `x`ten geçer."""
    left, y = _START[0] - 5, _START[1] + (_LOW + _HIGH) / 2

    return b"q %d %.3f m %.3f %.3f l %.3f %.3f l %d %.3f l h W n %sQ " % (
        left, y - 60,
        _START[0] + x + 30, y - 60,
        _START[0] + x - 30, y + 60,
        left, y + 60,
        _text(),
    )


def _next_column(x: float) -> bytes:
    """Aynı işlemdeki, sütun arasıyla ayrılmış sonraki metin."""
    width = 56.7

    return b"0 g BT /F1 %d Tf %d %d Td [(%s) %.3f (Toplam)] TJ ET " % (
        _SIZE, *_START, OLD.encode(), -(x - width) * 1000 / _SIZE
    )


OBSTACLES: dict[str, Callable[[float], bytes]] = {
    "text": lambda x: _text() + _text("Toplam", x),
    "text_before": lambda x: _text("Toplam", x) + _text(),
    "column": _next_column,
    "fill_over": lambda x: _text() + _box(b"0.2 0.4 0.9 rg")(x),
    "fill_under": lambda x: _box(b"0.2 0.4 0.9 rg")(x) + _text(),
    "white_over": lambda x: _text() + _box(b"1 g")(x),
    "rule": lambda x: _rule(x) + _text(),
    "image_over": lambda x: _text() + _image(x),
    "image_under": lambda x: _image(x) + _text(),
    "clip": _clip,
    "sloped_clip": _triangle,
}

# Metnin altında veya yanında öteden beri duran, engel olmayan içerik.
GROUNDS: dict[str, bytes] = {
    "plain": b"",
    "row_color": b"0.9 0.95 1 rg 100 405 420 40 re f ",
    "cell": b"0.5 G 1 w 140 405 400 40 re S ",
    "underline": b"0 G 1 w 150 416 400 0.01 re S ",
    "watermark": (
        b"q 0.88 g BT /F1 90 Tf 0.7071 0.7071 -0.7071 0.7071 130 250 Tm "
        b"(TASLAK) Tj ET Q "
    ),
    "lines_around": _text("Ust satirda uzun bir metin", 0, 24)
    + _text("Alt satirda uzun bir metin", 0, -24),
    "photo": b"q 420 0 0 40 100 405 cm /Im1 Do Q ",
}


def obstacle_case(
    kind: str, new: str, gap: float, page: int = 0, angle: int = 0
) -> Case:
    # Kısa metinde engel, eski metnin de sağında kalır.
    end = max(ink_end(new), ink_end(OLD))
    content = _turned(OBSTACLES[kind](end + gap * _SIZE), angle)

    return Case(kind, new, content, gap > 0, page)


def cases() -> list[Case]:
    # Her sayfa yönü, metin yönlerinin hepsiyle dönüşümlü denenir.
    angles = cycle(_TEXT_ANGLES)
    found = [
        obstacle_case(kind, new, gap, page, next(angles))
        for kind, (name, new), page in product(
            OBSTACLES, NEW.items(), _PAGE_ANGLES
        )
        for gap in ((*_HITS, *_CLEAR) if name in _LONGER else _CLEAR)
    ]
    found += [
        Case(kind, new, _turned(ground + _text(), next(angles)), True, page)
        for (kind, ground), new, page in product(
            GROUNDS.items(), NEW.values(), _PAGE_ANGLES
        )
    ]

    return [*found, *_edges(), *_annotations()]


def _turned(content: bytes, angle: int) -> bytes:
    """Bütün sayfa içeriği, metnin başladığı nokta çevresinde döner."""
    cos, sin = (f(math.radians(angle)) for f in (math.cos, math.sin))
    x, y = _START
    moved = x - x * cos + y * sin, y - x * sin - y * cos

    return b"q %.6f %.6f %.6f %.6f %.4f %.4f cm %sQ" % (
        cos, sin, -sin, cos, *moved, content
    )


def _edges() -> list[Case]:
    """Sayfanın kenarı: harf taşarsa yanlış, sığarsa doğru."""
    found = []

    for new, page in product(map(NEW.get, _LONGER), _PAGE_ANGLES):
        for gap in (*_HITS, *_CLEAR):
            x = 600 - _START[0] - ink_end(new) - gap * _SIZE
            found.append(Case("page_edge", new, _text(x=x), gap > 0, page))

    return found


def _annotations() -> list[Case]:
    found = []

    for new, page in product(map(NEW.get, _LONGER), _PAGE_ANGLES):
        for gap in (*_HITS, *_CLEAR):
            left = _START[0] + ink_end(new) + gap * _SIZE
            content = b"%s\n%%%.3f" % (_text(), left)
            found.append(Case("annotation", new, content, gap > 0, page))

    return found


def decide(case: Case) -> str:
    """Boşsa düzenleme yayınlandı; değilse ret nedeni."""
    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        source, output = Path(folder) / "a.pdf", Path(folder) / "b.pdf"
        fixtures.build(source, case.build)

        try:
            edit_text(source, output, 0, OLD, case.new, 0)
        except (EditRefused, OutputMismatch) as error:
            return str(error) if not output.exists() else "ÇIKTI OLUŞTU"

    return ""


def main(decide: Callable[[Case], str] = decide) -> None:
    tried = cases()

    with ProcessPoolExecutor(_WORKERS) as pool:
        reasons = list(pool.map(decide, tried, chunksize=4))

    table: dict[str, Counter] = {}

    for case, reason in zip(tried, reasons):
        name = {
            (True, True): "doğru kabul",
            (False, False): "doğru ret",
            (False, True): "YANLIŞ KABUL",
            (True, False): "yanlış ret",
        }[case.is_safe, not reason]
        table.setdefault(case.kind, Counter())[name] += 1

        if case.is_safe == bool(reason) and "-v" in sys.argv:
            print(name, case.kind, repr(case.new), case.rotate, reason, case.content)

    total: Counter = Counter()

    for kind, counts in table.items():
        total += counts
        print(f"{kind:16}", dict(counts))

    print(f"{'toplam':16}", dict(total))


if __name__ == "__main__":
    main()
