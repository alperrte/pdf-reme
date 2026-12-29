"""QtPdf karakterlerinin kaynak harflerle eşlenmesi.

Karşılaştırma metinle değil yerle yapılır: aynı kelimenin hangi geçişi
olduğu yalnızca yerinden bilinir."""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pikepdf

from .engines import QtCharacter, display_quads
from .reader import Glyph

# QtPdf kutuları tam puntoya yuvarlanır.
_ROUNDING = 1.0
_HALF = 0.5


@dataclass(frozen=True)
class Match:
    glyph: Glyph
    character: QtCharacter | None

    @property
    def is_same_text(self) -> bool:
        return self.character is not None and (
            self.character.text == self.glyph.text
        )


def match_characters(
    page: pikepdf.Page,
    glyphs: Sequence[Glyph],
    characters: Sequence[QtCharacter],
) -> list[Match]:
    """Boşluklar atlanır; QtPdf onları kendisi de ekler."""
    glyphs = [
        glyph for glyph in glyphs if glyph.text and not glyph.text.isspace()
    ]
    characters = [item for item in characters if not item.text.isspace()]

    if not glyphs or not characters:
        return [Match(glyph, None) for glyph in glyphs]

    centers = np.array(
        [
            (
                (item.box.left + item.box.right) / 2,
                (item.box.bottom + item.box.top) / 2,
            )
            for item in characters
        ]
    )
    corners = display_quads(page, glyphs)

    return [
        Match(glyph, _nearest(quad, characters, centers))
        for glyph, quad in zip(glyphs, corners)
    ]


def _nearest(
    quad: np.ndarray,
    characters: Sequence[QtCharacter],
    centers: np.ndarray,
) -> QtCharacter | None:
    along, across = quad[1] - quad[0], quad[3] - quad[0]
    width, height = np.linalg.norm(along), np.linalg.norm(across)

    if not width or not height:
        return None

    offsets = centers - quad.mean(axis=0)
    sideways = np.abs(offsets @ (along / width))
    upward = np.abs(offsets @ (across / height))
    near = upward <= height * _HALF + _ROUNDING
    sideways[~near] = np.inf
    best = int(sideways.argmin())

    if sideways[best] > width * _HALF + _ROUNDING:
        return None

    return characters[best]
