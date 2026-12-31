"""Sayfaya eklenen metinlerin, onları yazan koddan bağımsız denetimi.

Üç soru sorulur: sayfanın kendi içeriği bayt bayt aynı mı; eklenen her satır
istenen yerde, yönde ve biçimde mi; metin gerçekten görünüyor ve okunuyor mu?
Metnin var olan içeriğin üstüne gelmesi kullanıcının seçimidir."""

import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from itertools import islice
from math import ceil, cos, isclose, radians, sin
from pathlib import Path

import numpy as np
from pikepdf import Array, Dictionary, Object

from pdf_reme.application.editing.new_text import NewText, TextAlignment
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.text import Glyph
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.instructions import (
    Instruction,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.editing.document_comparison import (
    GraphComparison,
)
from pdf_reme.infrastructure.pdf.editing.font_check import check_added_fonts
from pdf_reme.infrastructure.pdf.editing.glyph_check import (
    READ_ERRORS,
    are_same_letters,
    compact,
    has_color,
    is_near,
    is_whole_on_page,
    joined,
)
from pdf_reme.infrastructure.pdf.editing.page_view import (
    INK,
    PageView,
    differs,
    user_quads,
)
from pdf_reme.infrastructure.pdf.editing.pixel_area import PixelArea
from pdf_reme.infrastructure.pdf.editing.qt_text import qt_page_text
from pdf_reme.infrastructure.pdf.editing.scope_writer import decoded_stream
from pdf_reme.infrastructure.pdf.editing.styled_fonts import line_metrics
from pdf_reme.infrastructure.pdf.editing.text_collision import (
    EditSide,
    inked,
)

_CONTENTS, _RESOURCES = "/Contents", "/Resources"
_OPENING = frozenset({"q"})
_CLOSING = frozenset({"ET", "EX", "EMC", "Q"})
_TEXT = frozenset({"q", "rg", "BT", "Tm", "Tf", "Tj", "ET", "Q"})
# Yazı boyutuna oranla.
_SIZE_TOLERANCE = 1e-3
# QtPdf'in harfi yuvarlayabileceği piksel sayısı.
_ROUNDED_PIXELS = 1


def check_added_texts(
    before: Path,
    after: Path,
    texts: Sequence[NewText],
    *,
    check_cancelled: Callable[[], None],
) -> None:
    """`before`: sayfanın eklenen metinler olmadan, `after`: `texts` ile tek
    sayfalık kopyası. İstenenden başka bir sonuç EditRefusedError verir."""
    try:
        with (
            PageView.open(before, check_cancelled) as old,
            PageView.open(after, check_cancelled) as new,
        ):
            _check_content(old, new, len(texts), check_cancelled)
            added = _added_glyphs(old, new)
            rest = iter(added)

            for text in texts:
                _check_text(new, text, rest)

            if next(rest, None) is not None:
                raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)

            _check_view(old, new, added)
            _check_reading(before, after, texts)
    except READ_ERRORS as error:
        raise EditRefusedError(EditRefusalReason.INVALID_OUTPUT) from error


def _check_content(
    old: PageView,
    new: PageView,
    count: int,
    check_cancelled: Callable[[], None],
) -> None:
    comparison = GraphComparison(check_cancelled)
    budget = ContentBudget(ContentLimits(), check_cancelled)
    base, composed = (_streams(view.page) for view in (old, new))
    # Sırasıyla: açan akış, sayfanın kendisi, kapatan akış, metinler.
    end = len(base) + 1

    if not (
        comparison.pair(old.page, new.page)
        and comparison.same(old.root, new.root)
        and comparison.same_entries(
            old.page, new.page, frozenset({_CONTENTS, _RESOURCES})
        )
        and len(composed) == end + 1 + count
        and all(map(comparison.same, base, composed[1:end]))
        and comparison.keeps_resources(
            old.page.get(_RESOURCES, Dictionary()), new.page.get(_RESOURCES)
        )
        and _has_only(composed[0], _OPENING, budget)
        and _has_only(composed[end], _CLOSING, budget)
        and all(
            _has_only(stream, _TEXT, budget) for stream in composed[end + 1 :]
        )
    ):
        raise EditRefusedError(EditRefusalReason.UNSELECTED_CONTENT_CHANGED)


def _streams(page: Object) -> list[Object]:
    contents = page.get(_CONTENTS)

    if contents is None:
        return []

    return list(contents) if isinstance(contents, Array) else [contents]


def _has_only(
    stream: Object, operators: frozenset[str], budget: ContentBudget
) -> bool:
    found: list[Instruction] = []

    return read_instructions(
        ContentStreams([decoded_stream(stream)]), found.append, budget
    ) and all(
        item.operands is not None and item.operator in operators
        for item in found
    )


def _added_glyphs(old: PageView, new: PageView) -> list[Glyph]:
    kept = old.content.glyphs
    found = new.content.glyphs[: len(kept)]

    if (
        len(found) != len(kept)
        or not are_same_letters(kept, found)
        or not is_near(user_quads(kept), user_quads(found))
    ):
        raise EditRefusedError(EditRefusalReason.UNSELECTED_TEXT_CHANGED)

    return list(new.content.glyphs[len(kept) :])


def _check_text(view: PageView, new: NewText, rest: Iterator[Glyph]) -> None:
    lines = [
        list(islice(rest, len(line)))
        for line in unicodedata.normalize("NFC", new.text).split("\n")
    ]
    glyphs = [glyph for line in lines for glyph in line]

    if (
        "\n".join(map(joined, lines)) != unicodedata.normalize("NFC", new.text)
        or not _is_placed(new, lines)
        or not all(_is_styled(view, new, glyph) for glyph in glyphs)
    ):
        raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)

    check_added_fonts(view, new, glyphs)


def _is_styled(view: PageView, new: NewText, glyph: Glyph) -> bool:
    size = view.visible_size(glyph)

    return (
        not glyph.reasons
        and has_color(glyph, new.color)
        and size is not None
        and isclose(size, new.size, rel_tol=_SIZE_TOLERANCE)
    )


def _is_placed(new: NewText, lines: Sequence[Sequence[Glyph]]) -> bool:
    """Satırlar, köşeleri metnin kendi eksenlerine çevrilince verilen
    noktanın altında eşit aralıkla ve istenen hizada mı?"""
    angle = radians(new.rotation)
    axes = np.array(
        ((cos(angle), -sin(angle)), (sin(angle), cos(angle)))
    )
    position = new.position.x, new.position.y
    ascent, height = line_metrics(new)
    baselines = []

    for index, line in enumerate(lines):
        if not line:
            continue

        # Köşeler: sol alt, sağ alt, sağ üst, sol üst.
        quads = (user_quads(line) - position) @ axes
        origins = (
            np.array([(glyph.origin.x, glyph.origin.y) for glyph in line])
            - position
        ) @ axes
        baseline = origins[0, 1]
        start, end = quads[0, 0, 0], quads[-1, 1, 0]
        anchor = {
            TextAlignment.LEFT: start,
            TextAlignment.CENTER: (start + end) / 2,
            TextAlignment.RIGHT: end,
        }[new.alignment]

        if not (
            is_near(quads[:, (0, 3), 0], origins[:, :1])
            and is_near(quads[:, 0, 1], quads[:, 1, 1])
            and is_near(quads[1:, 0, 0], quads[:-1, 1, 0])
            and is_near(origins[:, 1], baseline)
            and is_near(anchor, np.zeros(()))
            and start < end
        ):
            return False

        baselines.append((index, baseline))

    return is_near(
        np.array([baseline for _, baseline in baselines]),
        np.array([-ascent - index * height for index, _ in baselines]),
    )


def _check_view(old: PageView, new: PageView, added: Sequence[Glyph]) -> None:
    shown = inked(added)

    if not (
        all(is_whole_on_page(new, glyph) for glyph in shown)
        and _is_ink_on_page(new, shown)
    ):
        raise EditRefusedError(EditRefusalReason.OUTSIDE_VISIBLE_AREA)

    rest = new.without({glyph.source for glyph in added})

    if old.size != new.size or differs(old.full, rest).any():
        raise EditRefusedError(EditRefusalReason.UNSELECTED_CONTENT_CHANGED)

    if not EditSide(new, rest, shown).shows_all():
        raise EditRefusedError(EditRefusalReason.HIDDEN_RESULT)


def _is_ink_on_page(view: PageView, glyphs: Sequence[Glyph]) -> bool:
    """Eğik harfin mürekkebi, sayfaya sığan kutusunun yanından taşabilir."""
    margin = ceil(max(map(view.em, glyphs)))
    area = PixelArea.around(view.quads(glyphs), margin)
    (darkness,) = view.ink(area, glyphs)
    rows, columns = np.nonzero(darkness > INK)
    width, height = view.size

    return all(
        (
            (places >= -_ROUNDED_PIXELS) & (places < size + _ROUNDED_PIXELS)
        ).all()
        for places, size in (
            (rows + area.top, height),
            (columns + area.left, width),
        )
    )


def _check_reading(before: Path, after: Path, texts: Sequence[NewText]) -> None:
    """Bağımsız okuyucu her satırı eklendiği kadar fazladan buluyor mu?"""
    lines = Counter(
        filter(
            None,
            (compact(line) for new in texts for line in new.text.split("\n")),
        )
    )
    old, new = (compact(qt_page_text(path)) for path in (before, after))

    if any(new.count(line) < old.count(line) + lines[line] for line in lines):
        raise EditRefusedError(EditRefusalReason.TEXT_MISMATCH)
