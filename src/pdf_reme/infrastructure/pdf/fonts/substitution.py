"""Belgenin fontu yeni metni yazamadığında kullanılan paketli yazı tipleri.

Harfler biçimlendirme ve harf aralığı uygulanmadan, kendi genişlikleriyle yan
yana dizilir. Bu yolla doğru yazılamayacak metin reddedilir."""

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from itertools import groupby
from operator import itemgetter

import pikepdf

from pdf_reme.domain.text.characters import is_simple
from pdf_reme.infrastructure.pdf.fonts.embedding import (
    LIBERATION_MONO,
    LIBERATION_SANS,
    LIBERATION_SERIF,
    FontFile,
    FontStack,
)
from pdf_reme.infrastructure.pdf.fonts.font_style import FontStyle


class SubstitutionProblem(Enum):
    UNSUPPORTED_CHARACTER = "unsupported_character"
    COMPLEX_SCRIPT = "complex_script"
    NOT_EMBEDDABLE = "not_embeddable"


class SubstitutionError(Exception):
    """Metin paketli yazı tipleriyle yazılamıyor."""

    def __init__(self, reason: SubstitutionProblem) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class SubstituteRun:
    """Aynı paketli fontla yazılan ardışık harfler."""

    font: FontFile
    # (iki baytlık Identity-H kodu olan harf numarası, metni)
    glyphs: tuple[tuple[int, str], ...]
    # Toplam ilerleme; birim yazı boyutudur.
    width: float


def substitute(text: str, style: FontStyle) -> tuple[SubstituteRun, ...]:
    """Metnin tamamı paketli fontlarla yazılır. Yazı tipinde olmayan harf
    yedekten gelir."""
    family = LIBERATION_SANS

    if style.is_fixed_pitch:
        family = LIBERATION_MONO
    elif style.is_serif:
        family = LIBERATION_SERIF

    fonts = FontStack(family, style.is_bold, italic=style.is_italic)
    letters = [
        (*_drawn(fonts, character), character)
        for character in unicodedata.normalize("NFC", text)
    ]
    runs = []

    for font, group in groupby(letters, key=itemgetter(0)):
        glyphs = tuple((glyph, character) for _, glyph, character in group)
        width = sum(font.advance(glyph) for glyph, _ in glyphs)
        runs.append(SubstituteRun(font, glyphs, width))

    return tuple(runs)


def loses_italic(text: str, style: FontStyle) -> bool:
    """Eğik istendi ama harflerden en az biri dik dosyadan geliyor: yedek
    yazı tiplerinin eğik türü paketlenmez."""
    return style.is_italic and not all(
        run.font.is_italic for run in substitute(text, style)
    )


def embed(
    pdf: pikepdf.Pdf,
    font: FontFile,
    characters: Mapping[int, str],
) -> pikepdf.Object:
    """Yalnızca verilen harfleri (numara → metin) taşıyan Type0 font."""
    if not font.is_embeddable:
        raise SubstitutionError(SubstitutionProblem.NOT_EMBEDDABLE)

    return font.embed(pdf, characters)


def _drawn(fonts: FontStack, character: str) -> tuple[FontFile, int]:
    if not is_simple(character):
        raise SubstitutionError(SubstitutionProblem.COMPLEX_SCRIPT)

    problem = SubstitutionProblem.UNSUPPORTED_CHARACTER

    for font in fonts.fonts():
        glyph = font.glyph(character)

        if glyph is None:
            continue

        if font.is_embeddable:
            return font, glyph

        problem = SubstitutionProblem.NOT_EMBEDDABLE

    raise SubstitutionError(problem)
