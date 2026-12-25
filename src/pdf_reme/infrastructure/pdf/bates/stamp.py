"""Numaranın sayfaya seçilebilir metin olarak yazılması."""

from dataclasses import dataclass

import pikepdf
from pikepdf import Array, Dictionary, Name, Operator, Stream

from pdf_reme.application.bates.layout import Placement, place_text
from pdf_reme.application.bates.options import (
    MAX_OPACITY,
    BatesFormat,
    BatesStyle,
    Color,
)
from pdf_reme.infrastructure.pdf.bates.font import load_font
from pdf_reme.infrastructure.pdf.enhancement.page_geometry import (
    PageFrame,
    matrix,
    operands,
    scaling,
)

_DIGITS = "0123456789"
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
        self._font = load_font(style.font, style.bold)
        self._embedded = self._font.embed(
            pdf, f"{text_format.prefix}{text_format.suffix}{_DIGITS}"
        )
        self._state = (
            None
            if style.opacity == MAX_OPACITY
            else pdf.make_indirect(
                Dictionary(
                    Type=Name.ExtGState,
                    ca=style.opacity / MAX_OPACITY,
                )
            )
        )
        self._resources: dict[
            tuple[int, int], tuple[pikepdf.Object, str, str]
        ] = {}
        self._prefixes: dict[bytes, pikepdf.Object] = {}

    def stamp(self, page: pikepdf.Page, text: str) -> StampedPage:
        frame = PageFrame.of(page)
        unit = frame.user_unit
        placement = place_text(
            frame.width * unit,
            frame.height * unit,
            self._font.measure(text),
            self._style,
        )
        resources, font_name, state_name = self._extended_resources(page)
        content, before, closing = _isolation(page)
        after = closing + self._drawing(
            text, placement, frame, font_name, state_name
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
        )

    def _shared_prefix(self, content: bytes) -> pikepdf.Object:
        if content not in self._prefixes:
            self._prefixes[content] = self._pdf.make_stream(content)

        return self._prefixes[content]

    def _extended_resources(
        self,
        page: pikepdf.Page,
    ) -> tuple[pikepdf.Object, str, str]:
        """Sözlük başka sayfalarla paylaşılıyor olabilir; kopyası
        değiştirilir."""
        original = page.resources
        key = original.objgen if original.is_indirect else None

        if key in self._resources:
            return self._resources[key]

        copied = Dictionary(original)
        font_name = _add_resource(copied, "/Font", _FONT_NAME, self._embedded)
        state_name = ""

        if self._state is not None:
            state_name = _add_resource(
                copied, "/ExtGState", _STATE_NAME, self._state
            )

        extended = self._pdf.make_indirect(copied), font_name, state_name

        if key is not None:
            self._resources[key] = extended

        return extended

    def _drawing(
        self,
        text: str,
        placement: Placement,
        frame: PageFrame,
        font_name: str,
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

        origin = operands(
            matrix((1, 0, 0, 1, placement.text_left, placement.baseline))
        )
        parts += [
            "BT",
            f"{font_name} {_numbers(placement.font_size)} Tf",
            f"{_color(style.color)} rg",
            f"{_numbers(*origin)} Tm",
            f"<{self._font.encode(text).hex().upper()}> Tj",
            "ET",
            "Q",
            "EMC",
        ]

        return ("\n".join(parts) + "\n").encode("ascii")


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
