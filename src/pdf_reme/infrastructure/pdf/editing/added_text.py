"""Yeni metnin sayfaya gerçek içerik akışı olarak yazılması.

Sayfanın kendi akışları olduğu gibi kalır: önlerine `q`, arkalarına onların
açık bıraktıklarını kapatan bir akış, en sona da her metin için ayrı bir akış
eklenir. Metinler değişince bu akışlar temelden yeniden üretilir; hiç metin
kalmayınca temel nesnelerin kendisi döner."""

import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby

from pikepdf import Array, Dictionary, Object

from pdf_reme.application.editing.new_text import NewText, TextAlignment
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Matrix, Point, Quad
from pdf_reme.domain.document.source import ResourceCategory
from pdf_reme.domain.document.text import Glyph
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimitError,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.instructions import (
    Instruction,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.editing.scope_writer import (
    decoded_stream,
    dictionary,
    extended,
    free_names,
)
from pdf_reme.infrastructure.pdf.editing.styled_fonts import (
    font_style,
    line_metrics,
    substitute_styled,
)
from pdf_reme.infrastructure.pdf.editing.text_command import (
    font_operator,
    number,
)
from pdf_reme.infrastructure.pdf.editing.working_document import (
    PageObjects,
    WorkingDocument,
)
from pdf_reme.infrastructure.pdf.fonts.embedding import FontFile

# Var olan metni değiştirirken eklenen "PR" fontlarından ayrı tutulur.
_FONT_PREFIX = "PA"
_FONT_KEY = ResourceCategory.FONT.value
# Hizalama noktasının, satırın solundan ne kadar içeride olduğu.
_ANCHOR_SHARE = {
    TextAlignment.LEFT: 0.0,
    TextAlignment.CENTER: 0.5,
    TextAlignment.RIGHT: 1.0,
}
_OPENERS = {
    "q": "state",
    "BT": "text",
    "BMC": "marked",
    "BDC": "marked",
    "BX": "compatibility",
}
_CLOSERS = {
    "Q": "state",
    "ET": "text",
    "EMC": "marked",
    "EX": "compatibility",
}
# İçten dışa kapatma sırası.
_CLOSING = (
    ("text", b"ET"),
    ("compatibility", b"EX"),
    ("marked", b"EMC"),
    ("state", b"Q"),
)


@dataclass(frozen=True, slots=True)
class PlacedCharacter:
    text: str
    glyph: int
    font: FontFile
    # Satır yönünde, hizalama noktasından harfin başlangıcına.
    x: float
    advance: float


@dataclass(frozen=True, slots=True)
class TextLine:
    characters: tuple[PlacedCharacter, ...]
    # Taban çizgisinin başlangıcı, kullanıcı uzayında.
    origin: Point
    # Satır yönünde, hizalama noktasından satırın başlangıcına.
    x: float
    width: float


@dataclass(frozen=True, slots=True)
class TextLayout:
    """Ölçüler kullanıcı uzayındadır."""

    lines: tuple[TextLine, ...]
    # Bütün satırları kaplayan kutu.
    box: Quad
    line_height: float
    fonts: tuple[str, ...]
    # Eğik istendi ama harflerden en az biri dik dosyadan geliyor.
    lost_italic: bool


def measure_new_text(new: NewText) -> TextLayout:
    """Yazılamayan metin EditRefusedError verir."""
    texts = new.text.split("\n")

    if not all(map(_is_writable, "".join(texts))):
        raise EditRefusedError(EditRefusalReason.CONTROL_CHARACTER)

    style = font_style(new.family, new.is_bold, new.is_italic)
    lines = [
        substitute_styled(text, style, requires_bold=new.is_bold)
        for text in texts
    ]
    fonts = {run.font.name: run.font for runs in lines for run in runs}
    ascent, height = line_metrics(new)
    transform = Matrix.rotation(new.rotation) @ Matrix.translation(
        new.position.x, new.position.y
    )
    placed = []

    for index, runs in enumerate(lines):
        width = sum(run.width for run in runs) * new.size
        start = -width * _ANCHOR_SHARE[new.alignment]
        characters = []
        x = start

        for run in runs:
            for glyph, text in run.glyphs:
                advance = run.font.advance(glyph) * new.size
                characters.append(
                    PlacedCharacter(text, glyph, run.font, x, advance)
                )
                x += advance

        origin = transform.apply(Point(start, -(ascent + index * height)))
        placed.append(TextLine(tuple(characters), origin, start, width))

    left = min(line.x for line in placed)
    right = max(line.x + line.width for line in placed)
    bottom = -len(placed) * height

    return TextLayout(
        tuple(placed),
        Quad(
            *(
                transform.apply(Point(x, y))
                for x, y in (
                    (left, bottom),
                    (right, bottom),
                    (right, 0),
                    (left, 0),
                )
            )
        ),
        height,
        tuple(fonts),
        new.is_italic and not all(font.is_italic for font in fonts.values()),
    )


def write_added_texts(
    document: WorkingDocument,
    base: PageObjects,
    texts: Sequence[NewText],
    *,
    check_cancelled: Callable[[], None],
) -> PageObjects:
    """`base` sayfasının üstüne `texts`. Sayfayı değiştirmez; sonucu çağıran
    yerine koyar. Hata verirse hiçbir şey olmamıştır."""
    if not texts:
        return base

    layouts = [measure_new_text(text) for text in texts]
    streams = _stream_objects(base.contents)
    opening, closing = _isolation(streams, check_cancelled)
    resources = dictionary(base.resources)
    names, fonts = _embedded_fonts(document, resources, layouts)
    new_stream = document.new_stream

    return PageObjects(
        Array(
            [
                new_stream(opening),
                *streams,
                new_stream(closing),
                *(
                    new_stream(_text_stream(text, layout, names))
                    for text, layout in zip(texts, layouts, strict=True)
                ),
            ]
        ),
        extended(resources, {ResourceCategory.FONT: fonts}),
    )


def base_objects(
    composed: PageObjects, previous: PageObjects, text_count: int
) -> PageObjects:
    """Eklenmiş metin taşıyan sayfanın temel metni düzenlendikten sonraki
    yeni temeli. `previous`: düzenlemeden önceki temel."""
    if not text_count:
        return composed

    streams = list(composed.contents)[1 : -(text_count + 1)]
    contents = (
        Array(streams)
        if isinstance(previous.contents, Array)
        else next(iter(streams), None)
    )
    resources = dictionary(composed.resources)
    fonts = resources.get(_FONT_KEY)

    if isinstance(fonts, Dictionary):
        own = dictionary(dictionary(previous.resources).get(_FONT_KEY)).keys()
        resources = Dictionary(dict(resources.items()))
        resources[_FONT_KEY] = Dictionary(
            {
                name: font
                for name, font in fonts.items()
                if name in own or not name.startswith(f"/{_FONT_PREFIX}")
            }
        )

    return PageObjects(contents, resources)


def added_text_index(
    contents: Object | None, text_count: int, glyph: Glyph
) -> int | None:
    """Harf eklenmiş bir metninse o metnin sırası. `contents`: sayfanın
    `text_count` eklenmiş metin taşıyan içeriği."""
    if not text_count or glyph.source.form_path:
        return None

    index = glyph.source.span.start.stream - (len(contents) - text_count)

    return index if index >= 0 else None


def _is_writable(character: str) -> bool:
    # Bölünmez boşluk "yazdırılamaz" sayılır ama olağan metindir.
    return character.isprintable() or unicodedata.category(character) == "Zs"


def _stream_objects(contents: Object | None) -> list[Object]:
    if contents is None:
        return []

    return list(contents) if isinstance(contents, Array) else [contents]


def _isolation(
    streams: Sequence[Object], check_cancelled: Callable[[], None]
) -> tuple[bytes, bytes]:
    """Temel içeriğin önüne ve arkasına yazılacaklar: ardından gelen metin
    sayfanın başlangıç durumunda çizilir. Fazla `Q` de eklenen `q`lardan
    birini kapatır, altını boşaltmaz."""
    depths = dict.fromkeys(_OPENERS.values(), 0)
    lowest = 0

    def count(instruction: Instruction) -> None:
        nonlocal lowest

        if instruction.operator in _OPENERS:
            depths[_OPENERS[instruction.operator]] += 1
        elif instruction.operator in _CLOSERS:
            kind = _CLOSERS[instruction.operator]
            depths[kind] -= 1

            if kind == "state":
                lowest = min(lowest, depths[kind])
            else:
                depths[kind] = max(0, depths[kind])

    try:
        content = ContentStreams([decoded_stream(item) for item in streams])
        is_complete = read_instructions(
            content,
            count,
            ContentBudget(ContentLimits(), check_cancelled),
        )
    except ContentLimitError as error:
        raise EditRefusedError(
            EditabilityReason.CONTENT_LIMIT_EXCEEDED
        ) from error

    # Yarım komutun devamı sonraki akışlardan tamamlanırdı.
    if not is_complete:
        raise EditRefusedError(EditabilityReason.DAMAGED_CONTENT)

    opening = 1 - lowest
    depths["state"] += opening

    return (
        b"q\n" * opening,
        b"".join((operator + b"\n") * depths[kind] for kind, operator in _CLOSING),
    )


def _embedded_fonts(
    document: WorkingDocument,
    resources: Dictionary,
    layouts: Iterable[TextLayout],
) -> tuple[dict[str, str], dict[str, Object]]:
    """Yazı tipi adı → kaynak adı ve kaynak adı → gömülü font. Bir yazı tipi
    sayfadaki bütün metinler için bir kez gömülür."""
    fonts: dict[str, FontFile] = {}
    characters: dict[str, dict[int, str]] = {}

    for layout in layouts:
        for line in layout.lines:
            for item in line.characters:
                fonts[item.font.name] = item.font
                characters.setdefault(item.font.name, {})[item.glyph] = item.text

    names = dict(
        zip(
            fonts,
            free_names(resources, ResourceCategory.FONT, _FONT_PREFIX),
            strict=False,
        )
    )

    return names, {
        names[font]: document.new_font(fonts[font], characters[font])
        for font in fonts
    }


def _text_stream(
    new: NewText, layout: TextLayout, names: Mapping[str, str]
) -> bytes:
    turn = Matrix.rotation(new.rotation)
    lines = [b"q", b"%s rg" % _numbers(new.color.components), b"BT"]

    for line in layout.lines:
        if line.characters:
            matrix = (
                turn.a,
                turn.b,
                turn.c,
                turn.d,
                line.origin.x,
                line.origin.y,
            )
            lines.append(b"%s Tm" % _numbers(matrix))

        for font, run in groupby(line.characters, lambda item: item.font.name):
            codes = b"".join(item.glyph.to_bytes(2, "big") for item in run)
            lines.append(font_operator(names[font], new.size))
            lines.append(b"<%s> Tj" % codes.hex().encode())

    return b"\n".join([*lines, b"ET", b"Q"])


def _numbers(values: Iterable[float]) -> bytes:
    return b" ".join(map(number, values))
