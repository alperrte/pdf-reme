"""Okuyucudan geçmeden kurulan harfler. 10 puntoda her harf 5 birim ilerler,
taban çizgisinin 2 birim altından 8 birim üstüne uzanır."""

import math
from itertools import count
from uuid import uuid4

from pdf_reme.application.document_layout import analyze_layout
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Box, Point, Quad
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.page_geometry import PageGeometry
from pdf_reme.domain.document.source import (
    ContentSpan,
    PageReference,
    ResourceCategory,
    ResourceReference,
    SourceReference,
    StreamPosition,
)
from pdf_reme.domain.document.text import (
    Glyph,
    TextRenderingMode,
    TextStyle,
    Unresolved,
)

PAGE = PageReference(uuid4(), 0)
FONT = ResourceReference(PAGE, (), ResourceCategory.FONT, "/F1", None)
_instructions = count()


def write(
    text,
    x,
    y,
    *,
    size=10,
    angle=0,
    spacing=0.0,
    rise=0.0,
    mode=TextRenderingMode.FILL,
    reasons=frozenset(),
    font=FONT,
):
    """Tek komutun harfleri; `text` bir dizi ise her öğe bir harftir."""
    source = SourceReference(
        PAGE,
        (),
        next(_instructions),
        ContentSpan(StreamPosition(0, 0), StreamPosition(0, 1)),
    )
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def place(u, v):
        return Point(x + u * cos - v * sin, y + u * sin + v * cos)

    style = TextStyle(
        font,
        size,
        Unresolved.UNKNOWN,
        character_spacing=spacing,
        rise=rise,
        rendering_mode=mode,
    )
    width = size / 2
    glyphs = []

    for index, character in enumerate(text):
        u = index * (width + spacing)
        low, high = rise - 0.2 * size, rise + 0.8 * size
        blocked = set(reasons)

        if isinstance(character, Unresolved):
            blocked.add(EditabilityReason.UNKNOWN_CHARACTER)

        glyphs.append(
            Glyph(
                source,
                0,
                index,
                b"A",
                character,
                style,
                place(u, rise),
                Point((width + spacing) * cos, (width + spacing) * sin),
                Quad(
                    place(u, low),
                    place(u + width, low),
                    place(u + width, high),
                    place(u, high),
                ),
                frozenset(blocked),
            )
        )

    return glyphs


def content(*runs, rotation=0, width=600, height=800):
    box = Box(0, 0, width, height)

    return PageContent(
        PAGE,
        PageGeometry(box, box, rotation),
        glyphs=tuple(glyph for run in runs for glyph in run),
    )


def layout(*runs, **page):
    return analyze_layout(content(*runs, **page))


def line_texts(page):
    return [line.text for line in page.lines]


def center(box):
    return Point((box.left + box.right) / 2, (box.bottom + box.top) / 2)
