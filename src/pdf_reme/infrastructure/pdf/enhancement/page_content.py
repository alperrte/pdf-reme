"""Sayfa içeriğinin çizim sırasıyla okunması ve bir bölümünün dışarıda
bırakılarak yeniden yazılması."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import Enum

import numpy as np
import pikepdf
from pikepdf import Dictionary, Name, Operator, Stream

from pdf_reme.infrastructure.pdf.enhancement.page_geometry import matrix

_SHOW_TEXT = frozenset({"Tj", "TJ", "'", '"'})
_PAINT_PATH = frozenset({"S", "s", "f", "F", "f*", "B", "B*", "b", "b*"})
_INVISIBLE_TEXT = 3
_MAX_FORM_DEPTH = 20
# Üst üste kopyalanan formlarla patlayan içeriği keser.
_MAX_MARKS = 200_000
_MASK_KEYS = ("/ImageMask", "/SMask", "/Mask")
_FORM_ENCODING_KEYS = ("/Length", "/Filter", "/DecodeParms", "/Resources")


class MarkKind(str, Enum):
    IMAGE = "image"
    TEXT = "text"
    VECTOR = "vector"


@dataclass(frozen=True)
class Mark:
    """Sayfaya bir şey çizen tek işlem."""

    # Çizim sırası; formların içi de aynı sırada sayılır.
    order: int
    kind: MarkKind
    # Kullanıcı uzayına dönüşüm; görsel, birim kareyi doldurur.
    ctm: np.ndarray
    visible: bool = True
    # Görselde piksel boyutu.
    size: tuple[int, int] = (0, 0)
    is_bilevel: bool = False
    # Maskesiz görsel, alanının her pikselini boyar.
    is_opaque: bool = False
    # Sayfa içeriğine gömülü olmayan görselin nesnesi.
    image: Stream | None = None
    # Metinde gösterilen baytlar.
    text: bytes = b""
    # Harfleri font yerine sayfanın içeriği gibi çizilen metin.
    is_drawn_text: bool = False


@dataclass(frozen=True)
class RewrittenContent:
    data: bytes
    resources: Dictionary


# Çizimin sayfada görünür kalıp kalmayacağı.
KeepMark = Callable[[Mark], bool]


@dataclass
class _State:
    ctm: np.ndarray
    text_mode: int = 0
    # Yeniden yazılan içerikte o an geçerli olan mod.
    written_mode: int = 0
    is_type3: bool = False


@dataclass
class _Scope:
    """Sayfa veya form: kendi kaynakları ve yeni XObject sözlüğü."""

    resources: Dictionary
    xobjects: dict = field(default_factory=dict)
    # Kaynak sözlüğü kopyasında yeniden kullanılmaması gereken adlar.
    names: set = field(default_factory=set)


def read_marks(pdf: pikepdf.Pdf, page: pikepdf.Page) -> list[Mark]:
    marks: list[Mark] = []

    def record(mark: Mark) -> bool:
        marks.append(mark)

        return True

    _Writer(pdf, record, dry_run=True).run_page(page)

    return marks


def rewrite_content(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    keep: KeepMark,
) -> RewrittenContent:
    """`keep` dışında kalan görsel ve çizimler atılır; metin görünmez
    olarak kalır. Formlar kopyalanır, paylaşılan nesneler değişmez."""
    return _Writer(pdf, keep, dry_run=False).run_page(page)


class _Writer:
    def __init__(
        self,
        pdf: pikepdf.Pdf,
        keep: KeepMark,
        dry_run: bool,
    ) -> None:
        self._pdf = pdf
        self._keep = keep
        self._dry_run = dry_run
        self._count = 0

    def run_page(self, page: pikepdf.Page) -> RewrittenContent:
        return self._run(
            page, page.resources, _State(np.identity(3)), 0
        )

    def _run(
        self,
        content,
        resources,
        state: _State,
        depth: int,
    ) -> RewrittenContent:
        if depth > _MAX_FORM_DEPTH:
            raise ValueError("Form iç içe geçmesi çok derin.")

        # qpdf bozuk içeriği hata vermeden kırpar; tek iz, ayrıştırma
        # sırasında oluşan uyarılardır.
        self._pdf.get_warnings()
        instructions = pikepdf.parse_content_stream(content)

        if self._pdf.get_warnings():
            raise ValueError("İçerik akışı bozuk.")

        scope = _Scope(resources)
        scope.names.update(resources.get("/XObject", {}).keys())
        written: list = []
        stack: list[_State] = []

        for instruction in instructions:
            if isinstance(instruction, pikepdf.ContentStreamInlineImage):
                if self._keep_inline_image(instruction.iimage, state):
                    written.append(instruction)

                continue

            operation = str(instruction.operator)
            operands = instruction.operands

            if operation == "q":
                stack.append(replace(state))
            elif operation == "Q":
                # Fazladan Q, sarmalayan dönüşümü bozar.
                if not stack:
                    continue

                state = stack.pop()
            elif operation == "cm":
                state.ctm = matrix(operands) @ state.ctm
            elif operation == "Tr":
                state.text_mode = int(operands[0])
                continue
            elif operation == "Tf":
                state.is_type3 = _is_type3(resources, operands[0])
            elif operation in _SHOW_TEXT:
                self._write_text(instruction, state, written)
                continue
            elif operation in _PAINT_PATH or operation == "sh":
                if not self._keep(self._mark(MarkKind.VECTOR, state)):
                    if operation != "sh":
                        # Yol yine de bitmeli: ardından kırpma olabilir.
                        written.append(([], Operator("n")))

                    continue
            elif operation == "Do":
                self._write_xobject(operands[0], scope, state, written, depth)
                continue

            written.append(instruction)

        if self._dry_run:
            return RewrittenContent(b"", resources)

        written.extend(([], Operator("Q")) for _ in stack)
        copied = Dictionary(resources)

        if "/XObject" in copied or scope.xobjects:
            copied["/XObject"] = Dictionary(scope.xobjects)

        return RewrittenContent(
            pikepdf.unparse_content_stream(written), copied
        )

    def _mark(self, kind: MarkKind, state: _State, **details) -> Mark:
        self._count += 1

        if self._count > _MAX_MARKS:
            raise ValueError("Sayfa içeriği çok kalabalık.")

        return Mark(self._count, kind, state.ctm, **details)

    def _keep_inline_image(self, image, state: _State) -> bool:
        return self._keep(
            self._mark(
                MarkKind.IMAGE,
                state,
                size=(int(image.width), int(image.height)),
                is_bilevel=int(image.bits_per_component or 1) == 1,
            )
        )

    def _write_text(self, instruction, state: _State, written: list) -> None:
        # Type3 harfler kendi çizimleridir; Tr onları gizleyemez.
        visible = state.is_type3 or state.text_mode != _INVISIBLE_TEXT
        kept = self._keep(
            self._mark(
                MarkKind.TEXT,
                state,
                visible=visible,
                text=_shown_text(instruction.operands),
                is_drawn_text=state.is_type3,
            )
        )

        if state.is_type3 and not kept:
            return

        mode = state.text_mode if kept else _INVISIBLE_TEXT

        if mode != state.written_mode:
            written.append(([mode], Operator("Tr")))
            state.written_mode = mode

        written.append(instruction)

    def _write_xobject(
        self,
        name,
        scope: _Scope,
        state: _State,
        written: list,
        depth: int,
    ) -> None:
        xobject = scope.resources.get("/XObject", {}).get(str(name))

        if not isinstance(xobject, Stream):
            return

        if xobject.get("/Subtype") == Name.Form:
            form_state = replace(state)

            if "/Matrix" in xobject:
                form_state.ctm = matrix(xobject["/Matrix"]) @ state.ctm

            result = self._run(
                xobject,
                xobject.get("/Resources", scope.resources),
                form_state,
                depth + 1,
            )

            if self._dry_run:
                return

            name = self._add_form(xobject, result, scope)
        else:
            if not self._keep(
                self._mark(
                    MarkKind.IMAGE,
                    state,
                    size=(int(xobject.Width), int(xobject.Height)),
                    is_bilevel=_is_bilevel(xobject),
                    is_opaque=not any(key in xobject for key in _MASK_KEYS),
                    image=xobject,
                )
            ):
                return

            scope.xobjects[str(name)] = xobject

        written.append(([Name(str(name))], Operator("Do")))

    def _add_form(
        self,
        form,
        result: RewrittenContent,
        scope: _Scope,
    ) -> str:
        copied = self._pdf.make_stream(result.data)

        for key in list(form):
            if key not in _FORM_ENCODING_KEYS:
                copied[key] = form[key]

        copied["/Resources"] = result.resources
        name = unused_name(scope.names, "/PdfRemeForm")
        scope.names.add(name)
        scope.xobjects[name] = copied

        return name


def unused_name(names, prefix: str) -> str:
    number = 0

    while f"{prefix}{number}" in names:
        number += 1

    return f"{prefix}{number}"


def _is_bilevel(image) -> bool:
    if image.get("/ImageMask", False):
        return True

    if int(image.get("/BitsPerComponent", 8)) != 1:
        return False

    space = image.get("/ColorSpace")

    if not isinstance(space, pikepdf.Array) or space[0] != Name.Indexed:
        return True

    # Paletin iki rengi siyah ve beyaz olmayabilir.
    palette = space[3]
    colors = (
        palette.read_bytes()
        if isinstance(palette, Stream)
        else bytes(palette)
    )
    half = len(colors) // 2

    return {colors[:half], colors[half:]} == {b"\x00" * half, b"\xff" * half}


def _shown_text(operands) -> bytes:
    shown = b""

    for operand in operands:
        items = operand if isinstance(operand, pikepdf.Array) else [operand]
        shown += b"".join(
            bytes(item) for item in items if isinstance(item, pikepdf.String)
        )

    return shown


def _is_type3(resources, name) -> bool:
    font = resources.get("/Font", {}).get(str(name))

    return font is not None and font.get("/Subtype") == Name.Type3
