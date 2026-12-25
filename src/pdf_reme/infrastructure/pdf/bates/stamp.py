"""Numaranın sayfaya seçilebilir metin olarak yazılması."""

from codecs import BOM_UTF16_BE
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from itertools import groupby

import pikepdf
from pikepdf import Array, Dictionary, Name, Operator, Stream

from pdf_reme.application.bates.layout import Placement, place_text
from pdf_reme.application.bates.options import (
    MAX_OPACITY,
    BatesFormat,
    BatesPosition,
    BatesStyle,
    Color,
)
from pdf_reme.application.bates.overlap import choose_position
from pdf_reme.infrastructure.pdf.bates.font import (
    FontFile,
    Glyph,
    ShapedText,
    glyph_texts,
    load_fonts,
)
from pdf_reme.infrastructure.pdf.bates.page_ink import PageInk
from pdf_reme.infrastructure.pdf.enhancement.page_geometry import (
    PageFrame,
    operands,
    scaling,
)

_DIGITS = "0123456789"
# Kalını olmayan yazı tipinde harflerin çevresine çekilen çizgi; yazı
# boyutuna oranı.
_BOLD_STROKE = 0.03
# Bu kadar kayma (yazı boyutuna oranı) gözle görülmez.
_SAME_PLACE = 0.002
_FONT_NAME = "/BatesFont"
_STATE_NAME = "/BatesState"
_SAVE, _RESTORE = Operator("q"), Operator("Q")


@dataclass(frozen=True)
class StampedPage:
    """Çıktı denetiminin beklediği değerler."""

    text: str
    # Sayfanın kendi içeriğinin önüne ve arkasına eklenenler.
    before: bytes
    after: bytes
    # Kaynaktaki içerik olduğu gibi kullanılamadıysa yenisi.
    content: bytes | None
    # Ekrandaki yeri; ölçü birimi sayfanınki.
    left: float
    bottom: float
    right: float
    top: float
    # Bir birimin punto karşılığı.
    user_unit: float
    position: BatesPosition
    # `ink` verildiyse: seçilen yer dolu mu?
    overlaps: bool


class PageStamper:
    """Bir belgenin sayfalarını numaralar; font ve kaynak sözlükleri
    sayfalar arasında paylaşılır."""

    def __init__(
        self,
        pdf: pikepdf.Pdf,
        style: BatesStyle,
        text_format: BatesFormat,
    ) -> None:
        self._pdf = pdf
        self._style = style
        self._fonts = load_fonts(style.font, style.bold)
        # Rakamlar komşu harflerin biçimini değiştirmez: hepsini içeren
        # bu metin, numaralarda kullanılacak bütün harfleri verir.
        sample = f"{text_format.prefix}{_DIGITS}{text_format.suffix}"
        self._texts = glyph_texts(self._fonts.shape(sample))
        self._embedded = {
            font: font.embed(pdf, characters)
            for font, characters in self._texts.items()
        }
        self._state = (
            None
            if style.opacity == MAX_OPACITY
            else pdf.make_indirect(
                Dictionary(
                    Type=Name.ExtGState,
                    ca=style.opacity / MAX_OPACITY,
                    CA=style.opacity / MAX_OPACITY,
                )
            )
        )
        self._resources: dict[
            tuple[int, int],
            tuple[pikepdf.Object, dict[FontFile, str], str],
        ] = {}
        self._prefixes: dict[bytes, pikepdf.Object] = {}

    def stamp(
        self,
        page: pikepdf.Page,
        text: str,
        ink: PageInk | None = None,
    ) -> StampedPage:
        """`ink`: sayfanın doluluğu; biliniyorsa çakışmaya bakılır."""
        frame = PageFrame.of(page)
        unit = frame.user_unit
        shaped = self._fonts.shape(text)
        style, overlaps = self._style, False

        if ink is not None:
            free = ink.free_positions(shaped.metrics, style)

            if style.avoid_overlap:
                style = replace(
                    style, position=choose_position(style.position, free)
                )

            overlaps = style.position not in free
        placement = place_text(
            frame.width * unit,
            frame.height * unit,
            shaped.metrics,
            style,
        )
        resources, font_names, state_name = self._extended_resources(page)
        content, before, closing = _isolation(page)
        after = closing + self._drawing(
            text, shaped, placement, frame, font_names, state_name
        )
        streams = _content_streams(page)

        if content is not None:
            streams = [self._pdf.make_stream(content)]

        page.obj.Resources = resources
        page.obj.Contents = Array(
            [
                self._shared_prefix(before),
                *streams,
                self._pdf.make_stream(after),
            ]
        )

        return StampedPage(
            text,
            before,
            after,
            content,
            placement.left / unit,
            placement.bottom / unit,
            (placement.left + placement.width) / unit,
            (placement.bottom + placement.height) / unit,
            unit,
            style.position,
            overlaps,
        )

    def _shared_prefix(self, content: bytes) -> pikepdf.Object:
        if content not in self._prefixes:
            self._prefixes[content] = self._pdf.make_stream(content)

        return self._prefixes[content]

    def _extended_resources(
        self,
        page: pikepdf.Page,
    ) -> tuple[pikepdf.Object, dict[FontFile, str], str]:
        """Sözlük başka sayfalarla paylaşılıyor olabilir; kopyası
        değiştirilir."""
        original = page.resources
        key = original.objgen if original.is_indirect else None

        if key in self._resources:
            return self._resources[key]

        copied = Dictionary(original)
        font_names = {
            font: _add_resource(copied, "/Font", _FONT_NAME, embedded)
            for font, embedded in self._embedded.items()
        }
        state_name = ""

        if self._state is not None:
            state_name = _add_resource(
                copied, "/ExtGState", _STATE_NAME, self._state
            )

        extended = self._pdf.make_indirect(copied), font_names, state_name

        if key is not None:
            self._resources[key] = extended

        return extended

    def _drawing(
        self,
        text: str,
        shaped: ShapedText,
        placement: Placement,
        frame: PageFrame,
        font_names: dict[FontFile, str],
        state_name: str,
    ) -> bytes:
        style = self._style
        unit = frame.user_unit
        to_page = scaling(1 / unit, 1 / unit) @ frame.to_user
        parts = [
            # Ekran okuyucu ve metin çıkaranlar için: sayfa içeriği değil.
            "/Artifact <</Type /Pagination /Subtype /BatesN>> BDC",
            "q",
            f"{_numbers(*operands(to_page))} cm",
        ]

        if state_name:
            parts.append(f"{state_name} gs")

        if style.background is not None:
            parts.append(f"{_color(style.background)} rg")
            parts.append(
                _numbers(
                    placement.left,
                    placement.bottom,
                    placement.width,
                    placement.height,
                )
                + " re f"
            )

        lines = ["BT", *self._glyphs(shaped, placement, font_names), "ET"]

        if not shaped.has_right_to_left and not self._is_plain(shaped.glyphs):
            # Harfler metindeki sırayla veya bire bir çizilmez; kopyalanan
            # ve aranan metin doğru kalsın.
            lines = [_actual_text(text), *lines, "EMC"]

        parts += [*lines, "Q", "EMC"]

        return ("\n".join(parts) + "\n").encode("ascii")

    def _glyphs(
        self,
        shaped: ShapedText,
        placement: Placement,
        font_names: dict[FontFile, str],
    ) -> Iterator[str]:
        """Kendi genişliği kadar ilerleyen harfler tek seferde yazılır."""
        size = placement.font_size
        is_first, is_outlined = True, False

        for font, glyphs in groupby(shaped.glyphs, lambda glyph: glyph.font):
            yield f"{font_names[font]} {_numbers(size)} Tf"

            if is_first:
                yield f"{_color(self._style.color)} rg"
                is_first = False

            if is_outlined == font.has_bold:
                is_outlined = not font.has_bold

                if is_outlined:
                    yield f"{_color(self._style.color)} RG"
                    yield f"{_numbers(size * _BOLD_STROKE)} w 2 Tr"
                else:
                    yield "0 Tr"

            # Sağdan sola yazının sırasını okuyucular kendileri çözer;
            # yalnızca birlikte çizilen karakterler işaretlenir.
            for is_plain, run in (
                self._readable(glyphs)
                if shaped.has_right_to_left
                else [(True, glyphs)]
            ):
                if not is_plain:
                    yield _actual_text(run[0].text)

                for part in _continuous(run):
                    origin = (
                        placement.text_left + part[0].x * size,
                        placement.baseline + part[0].y * size,
                    )
                    codes = "".join(f"{glyph.index:04X}" for glyph in part)
                    yield f"{_numbers(1, 0, 0, 1, *origin)} Tm"
                    yield f"<{codes}> Tj"

                if not is_plain:
                    yield "EMC"

    def _is_plain(self, glyphs: Iterable[Glyph]) -> bool:
        return all(is_plain for is_plain, _ in self._readable(glyphs))

    def _readable(
        self,
        glyphs: Iterable[Glyph],
    ) -> Iterator[tuple[bool, list[Glyph]]]:
        """(fonttaki karşılığıyla okunur, harfler): birkaç harfin birlikte
        çizdiği karakterler ayrı verilir."""
        plain: list[Glyph] = []

        for _, group in groupby(glyphs, lambda glyph: glyph.start):
            cluster = list(group)
            first = cluster[0]

            if (
                len(cluster) == 1
                and self._texts[first.font][first.index] == first.text
            ):
                plain.append(first)
                continue

            if plain:
                yield True, plain
                plain = []

            yield False, cluster

        if plain:
            yield True, plain


def _actual_text(text: str) -> str:
    encoded = BOM_UTF16_BE + text.encode("utf-16-be")

    return f"/Span <</ActualText <{encoded.hex().upper()}>>> BDC"


def _continuous(glyphs: Iterable[Glyph]) -> Iterator[list[Glyph]]:
    run: list[Glyph] = []

    for glyph in glyphs:
        if run:
            last = run[-1]
            expected = last.x + last.font.advance(last.index)

            if (
                abs(glyph.x - expected) > _SAME_PLACE
                or abs(glyph.y - last.y) > _SAME_PLACE
            ):
                yield run
                run = []

        run.append(glyph)

    if run:
        yield run


def _isolation(
    page: pikepdf.Page,
) -> tuple[bytes | None, bytes, bytes]:
    """Sayfanın kendi içeriği koordinatları değiştirip geri almamış
    olabilir. (yeni içerik veya None, öne eklenecek, arkaya eklenecek)."""
    if not _content_streams(page):
        return None, b"q\n", b"\nQ\n"

    try:
        instructions = pikepdf.parse_content_stream(page, "q Q")
        depth = lowest = 0

        for _, operator in instructions:
            depth += 1 if operator == _SAVE else -1
            lowest = min(lowest, depth)

        if lowest == 0:
            return None, b"q\n", b"\n" + b"Q\n" * (depth + 1)

        # Karşılığı olmayan "Q" görüntüleyicilerde yok sayılır; öne
        # eklenen "q" ona karşılık olup görünümü değiştirmesin.
        content, depth = _without_stray_restores(page)
    except pikepdf.PdfError:
        # Bozuk içerik: yerin doğruluğunu çıktı denetimi yakalar.
        return None, b"q\n", b"\nQ\n"

    return content, b"q\n", b"\n" + b"Q\n" * (depth + 1)


def _without_stray_restores(page: pikepdf.Page) -> tuple[bytes, int]:
    kept = []
    depth = 0

    for instruction in pikepdf.parse_content_stream(page):
        if instruction.operator == _RESTORE:
            if depth == 0:
                continue

            depth -= 1
        elif instruction.operator == _SAVE:
            depth += 1

        kept.append(instruction)

    return pikepdf.unparse_content_stream(kept), depth


def _content_streams(page: pikepdf.Page) -> list[pikepdf.Object]:
    contents = page.obj.get("/Contents")

    if isinstance(contents, Stream):
        return [contents]

    if isinstance(contents, Array):
        return [item for item in contents if isinstance(item, Stream)]

    return []


def _add_resource(
    resources: pikepdf.Object,
    category: str,
    name: str,
    value: pikepdf.Object,
) -> str:
    entries = Dictionary(resources.get(category, Dictionary()))
    unique, number = name, 1

    while unique in entries:
        number += 1
        unique = f"{name}{number}"

    entries[unique] = value
    resources[category] = entries

    return unique


def _color(color: Color) -> str:
    return _numbers(*(value / 255 for value in color))


def _numbers(*values: float) -> str:
    return " ".join(f"{value:.4f}" for value in values)
