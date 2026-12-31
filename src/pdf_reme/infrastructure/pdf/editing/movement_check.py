"""Düzenlemede kaymasına izin verilen harfler.

Karar, kaynak sayfada çizilmiş harflerin yerlerinden ve metninden verilir.
Yazan kodun (`text_flow`) kuralı ve ölçüleri bilerek kullanılmaz: ondaki bir
hata burada yakalanmalıdır."""

import re
from collections.abc import Sequence

import numpy as np

from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.text import Glyph
from pdf_reme.infrastructure.pdf.editing.page_view import PageView, user_quads

# Yazı boyutuna oranla: bitişik harflerin en geniş arası, çizilmiş boşluğun en
# dar hali ve sütun sayılmayan en geniş kelime arası.
_JOINED = 0.18
_TOUCHING = 0.05
_WIDEST_SPACE = 0.55
# Bundan geniş ara sütun da sayılabilir; metin orada durabilir.
_UNCERTAIN_SPACE = 0.45
_ROUNDOFF = 0.01
_LEADER = re.compile(r"_{3}|(?:[._·] ?){4}|(?:[.·] ){2}[.·]|[.·]{3}(?= ?[0-9])")
_UNIT = re.compile(
    r"[A-Z]{1,3}|[^\w\s]+|(?i:[kcm]?m[²³]?|km/(?:h|sa)|[km]?g|m?l|lb|oz|pcs"
    r"|adet|kwh?|w|euro|lira|dolar|dollars)"
)
# Kısaltma olamayacak kadar uzun bir kelimenin noktası, ünlem veya soru.
_SENTENCE_END = re.compile(r"(?:\w{5}\.|[!?])$")
_LONGEST_SENTENCE_END = 6
_UNKNOWN = "\N{REPLACEMENT CHARACTER}"


def movable_letters(
    view: PageView, selected: Sequence[Glyph], following: Sequence[Glyph]
) -> set[int]:
    """`selected` harflerinden sonra aynı komutta gelen `following`
    harflerinden baştan kaçı kayabilir? Kelimenin kalanı, akışın tamamı ya da
    sütun da sayılabilecek bir araya kadarı; kelime hiç bölünmez."""
    visible = [
        index
        for index, glyph in enumerate(selected)
        if not _text(glyph).isspace()
    ]

    if not visible:
        return {0}

    last = selected[visible[-1]]
    # Seçimin sonundaki boşluk da sonraki kelimeyle aradaki boşluktur.
    spaces = selected[visible[-1] + 1 :]
    axes = view.axes(last)

    if axes is None:
        raise EditRefusedError(EditRefusalReason.TOO_SMALL_TO_VERIFY)

    line, places, stops = _read_line(
        axes[0] / (axes[0] @ axes[0]), last, spaces, following
    )
    leader = _LEADER.search(line)
    line = line[: leader.start()] if leader else line
    word = line.split(" ", 1)[0]
    # Seçimin son harfi `following` içinde değildir.
    least = places[len(word) - 1] if word else 0

    if word == line or _holds_value(line):
        return {least}

    most = places[len(line.rstrip()) - 1]

    return {least, most, *(stop for stop in stops if least < stop < most)}


def _read_line(
    right: np.ndarray,
    last: Glyph,
    spaces: Sequence[Glyph],
    following: Sequence[Glyph],
) -> tuple[str, list[int], list[int]]:
    """Sütun arasına kadar metin; her karakteri için, onunla biten harflerin
    sayısı; sütun da sayılabilecek aralardan önceki harflerin sayıları."""
    line = _text(last)
    places = [0] * len(line)
    stops: list[int] = []
    pen, space, drawn = last, 0.0, 0

    for count, glyph in enumerate(
        (*spaces, *following), start=1 - len(spaces)
    ):
        text = _text(glyph)

        if text.isspace():
            quad = user_quads([glyph])[0]
            space = max(space, float((quad[1] - quad[0]) @ right))
            drawn += 1
            continue

        gap = float(
            right
            @ (
                glyph.origin.x - pen.origin.x - pen.advance.x,
                glyph.origin.y - pen.origin.y - pen.advance.y,
            )
        )

        if not -_JOINED <= gap + _ROUNDOFF <= _ROUNDOFF * 2 + max(
            _WIDEST_SPACE, space
        ):
            break

        # Cümle sonu dışında iki boşluk, hizalama içindir.
        if drawn > 1 and not _SENTENCE_END.search(
            line[-_LONGEST_SENTENCE_END:]
        ):
            break

        if drawn > 1 or gap > max(_UNCERTAIN_SPACE, space + _ROUNDOFF / 2):
            stops.append(places[-1])

        if gap > (_TOUCHING if space else _JOINED):
            line += " "
            places.append(count)

        line += text
        places += [count] * len(text)
        pen, space, drawn = glyph, 0.0, 0

    return line, places, stops


def _holds_value(line: str) -> bool:
    """Satırda form etiketi, okunamayan harf veya sonda tutar, tarih gibi bir
    değer var mı?"""
    if _UNKNOWN in line or ": " in line or line.endswith(":"):
        return True

    _, *words = line.split()

    while words and _UNIT.fullmatch(words[-1]):
        words.pop()

    return (
        line[-1] not in ".,;!?)"
        and bool(words)
        and any(map(str.isdecimal, words[-1]))
    )


def _text(glyph: Glyph) -> str:
    return glyph.text if isinstance(glyph.text, str) else _UNKNOWN
