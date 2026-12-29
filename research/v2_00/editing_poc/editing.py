"""Seçilen metnin ve görsel kullanımının içerik akışında değiştirilmesi.

Yalnızca seçilen işlemin baytları değişir. Paylaşılan akış, kaynak
sözlüğü ve form önce kopyalanır; öbür kullanımları etkilenmez."""

import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from itertools import groupby, pairwise
from math import dist, hypot
from pathlib import Path
from tempfile import TemporaryDirectory

import pikepdf
from pikepdf import Array, Dictionary, Name, Stream

from pdf_reme.application.bates.errors import BatesError
from pdf_reme.application.bates.options import BatesFont
from pdf_reme.infrastructure.pdf.bates.font import (
    FontFile,
    FontStack,
    ShapedText,
    glyph_texts,
    load_fonts,
)
from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher
from pdf_reme.infrastructure.pdf.pdf_source import (
    ensure_source_unchanged,
    open_compressible_source,
    source_fingerprint,
)

from .content import DamagedContentError, Patch, content_streams
from .fonts import PdfFont
from .matrices import Matrix, invert, multiply
from .reader import (
    Glyph,
    ImageOccurrence,
    PageContent,
    Scope,
    TextShow,
    is_word_space,
)

# Aynı işlemde bundan büyük ara, sonraki metnin ayrı bir sütun olduğunu
# gösterir (TJ birimi: yazı boyutunun binde biri).
_COLUMN_GAP = 1500
_SUBSET_TAG_LENGTH = 6
# Kalın veya gölgeli görünsün diye üst üste yazılmış aynı harfin en çok ne
# kadar kaydırıldığı (yazı boyutu oranı).
_DUPLICATE_SHIFT = 0.15
# Harfleri yan yana dizilerek doğru yazılan yazılar (Unicode adının başı).
_SIMPLE_SCRIPTS = (
    "LATIN ",
    "GREEK ",
    "CYRILLIC ",
    "CJK ",
    "HIRAGANA ",
    "KATAKANA ",
)
_RIGHT_TO_LEFT = frozenset({"R", "AL", "AN"})


class EditRefused(ValueError):
    """Değişiklik güvenle yapılamıyor; belgeye dokunulmadı."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class TextEdit:
    old_text: str
    new_text: str
    old_font: str
    # Boşsa özgün font kullanıldı.
    substitute_fonts: tuple[str, ...]
    # Kullanıcı uzayı ölçeğinden bağımsız, metin uzayında.
    old_width: float
    new_width: float


def save_edited(
    source: Path,
    output: Path,
    change: Callable[[pikepdf.Pdf], object],
    check: Callable[[Path], None],
) -> object:
    """Kaynağa dokunmadan düzenler; `check` geçmezse çıktı oluşmaz."""
    publisher = OutputPublisher()
    publisher.ensure_absent(output)
    fingerprint = source_fingerprint(source)

    with TemporaryDirectory(prefix="pdf-reme-v2-") as folder:
        candidate = Path(folder) / "candidate.pdf"

        with open_compressible_source(source) as pdf:
            result = change(pdf)
            pdf.save(candidate, fix_metadata_version=False)

        check(candidate)
        ensure_source_unchanged(source, fingerprint)
        publisher.publish(candidate, output)

    return result


def replace_text(
    pdf: pikepdf.Pdf,
    content: PageContent,
    selection: Sequence[Glyph],
    text: str,
) -> TextEdit:
    """Seçilen harflerin yerine `text`; boşsa seçim silinir."""
    text = unicodedata.normalize("NFC", text)
    _require_editable(content, selection, text)
    by_show: dict[TextShow, list[Glyph]] = {}

    for glyph in selection:
        by_show.setdefault(glyph.show, []).append(glyph)

    first = selection[0]
    writer = _TextWriter(pdf, content, first.show)
    replacement = writer.write(text)
    patches = [
        _show_patch(glyphs, replacement if index == 0 else None)
        for index, glyphs in enumerate(by_show.values())
    ]
    write_scope(
        pdf,
        content,
        first.show.scope,
        patches,
        {"/Font": writer.new_fonts},
    )

    return TextEdit(
        "".join(glyph.text for glyph in selection),
        text,
        first.show.state.font.name,
        tuple(font.name for font in writer.substitutes),
        sum(glyph.advance for glyph in selection),
        replacement.width,
    )


def replace_image(
    pdf: pikepdf.Pdf,
    content: PageContent,
    occurrence: ImageOccurrence,
    image: Stream,
) -> None:
    """Görselin yalnızca bu kullanımı; yeri ve boyutu korunur."""
    name = _new_name(content, occurrence.scope, "/XObject", "Im")
    write_scope(
        pdf,
        content,
        occurrence.scope,
        [occurrence.instruction.replaced_by(_do(name))],
        {"/XObject": {name: image}},
    )


def transform_image(
    pdf: pikepdf.Pdf,
    content: PageContent,
    occurrence: ImageOccurrence,
    change: Matrix,
) -> None:
    """Görsel, sayfanın kullanıcı uzayında `change` kadar taşınır veya
    ölçeklenir. Etkin bir kırpma alanı varsa değişmez."""
    local = multiply(
        multiply(occurrence.matrix, change), _inverse(occurrence.matrix)
    )
    source = content.scopes[occurrence.scope].source.data
    item = occurrence.instruction
    drawn = source[item.start : item.end]
    data = b"q " + numbers(local) + b" cm " + drawn + b" Q"
    write_scope(
        pdf,
        content,
        occurrence.scope,
        [occurrence.instruction.replaced_by(data)],
        {},
    )


def delete_image(
    pdf: pikepdf.Pdf, content: PageContent, occurrence: ImageOccurrence
) -> None:
    write_scope(
        pdf,
        content,
        occurrence.scope,
        [occurrence.instruction.replaced_by(b"")],
        {},
    )


def _require_editable(
    content: PageContent, selection: Sequence[Glyph], text: str
) -> None:
    _require_sound(content)

    if not selection:
        raise EditRefused("empty_selection")

    reasons = {reason for glyph in selection for reason in glyph.reasons}

    if reasons:
        raise EditRefused(min(reason.value for reason in reasons))

    if len({glyph.show.scope for glyph in selection}) > 1:
        raise EditRefused("selection_in_several_forms")

    if any(
        not character.isprintable()
        # Bölünmez boşluk gibi boşluklar da yazdırılamaz sayılıyor.
        and unicodedata.category(character) != "Zs"
        for character in text
    ):
        raise EditRefused("control_character")

    # Arada seçilmemiş harf kalırsa onun yeri korunamaz.
    chosen = set(selection)
    selected_shows = {glyph.show for glyph in selection}
    runs = groupby(
        (item for item in content.glyphs if item.show in selected_shows),
        key=lambda item: (item.show, item in chosen),
    )

    if sum(is_chosen for (_, is_chosen), _ in runs) != len(selected_shows):
        raise EditRefused("scattered_selection")

    # Harfleri sağdan sola veya karışık sırayla çizen işlemde yeni metnin
    # başlayacağı yer seçimin solu değildir.
    if any(
        not _follows(glyph, later)
        for glyph, later in pairwise(selection)
        if glyph.show is later.show
    ):
        raise EditRefused("scattered_selection")

    for show in selected_shows:
        _inverse(show.matrix)

    if _has_duplicate(content, selection):
        raise EditRefused("duplicated_text")


def _has_duplicate(content: PageContent, selection: Sequence[Glyph]) -> bool:
    """Seçilen harfin aynısı, seçilmeden kalan bir işlemle aynı yere yine
    yazılmış mı? Yalnızca biri değişse ikisi üst üste görünürdü."""
    chosen = set(selection)
    others: dict[str | None, list[Glyph]] = {}

    for glyph in content.glyphs:
        if glyph not in chosen:
            others.setdefault(glyph.text, []).append(glyph)

    for glyph in selection:
        if glyph.text.isspace():
            continue

        _, _, c, d, _, _ = glyph.show.matrix
        limit = _DUPLICATE_SHIFT * abs(glyph.show.state.size) * hypot(c, d)

        if any(
            dist(glyph.origin, other.origin) < limit
            for other in others.get(glyph.text, ())
        ):
            return True

    return False


def _follows(glyph: Glyph, later: Glyph) -> bool:
    state = glyph.show.state

    return (
        glyph.place < later.place
        and (later.start - glyph.start) * state.size * state.scale >= 0
    )


def _require_sound(content: PageContent) -> None:
    if content.problems:
        raise EditRefused(min(item.value for item in content.problems))


# Metin


@dataclass(frozen=True)
class _Part:
    """Aynı fontla yazılan dizi. `font_name` boşsa özgün font."""

    data: bytes
    width: float
    font_name: str = ""


@dataclass(frozen=True)
class _Replacement:
    parts: tuple[_Part, ...] = ()

    @property
    def width(self) -> float:
        return sum(part.width for part in self.parts)


@dataclass
class _TextWriter:
    pdf: pikepdf.Pdf
    content: PageContent
    show: TextShow
    new_fonts: dict[str, pikepdf.Object] = field(default_factory=dict)
    substitutes: list[FontFile] = field(default_factory=list)

    def write(self, text: str) -> _Replacement:
        if not text:
            return _Replacement()

        state = self.show.state
        used = {
            glyph.code
            for glyph in self.content.glyphs
            if glyph.show.state.font is state.font and glyph.text
        }
        data = state.font.encode(text, used)

        if data is not None:
            if not all(map(_is_simple, text)):
                raise EditRefused("complex_script")

            width = sum(
                state.advance(
                    state.font.width(code),
                    is_space=is_word_space(state.font, code),
                )
                for _, code in state.font.codes(data)
            )

            return _Replacement((_Part(data, width),))

        # Yarısı özgün, yarısı yedek fontla yazılmış kelime çirkin durur;
        # yeni metnin tamamı yedek fontla yazılır.
        return self._substituted(text)

    def _substituted(self, text: str) -> _Replacement:
        state = self.show.state

        if not state.font_name or state.font_scope != self.show.scope:
            # Özgün fonta geri dönülemez; sonraki metin bozulurdu.
            raise EditRefused("font_not_restorable")

        shaped = _shape(_font_stack(state.font), text)
        names = {}

        for font, characters in glyph_texts(shaped).items():
            name = _new_name(
                self.content,
                self.show.scope,
                "/Font",
                "PR",
                taken=self.new_fonts,
            )
            self.new_fonts[name] = _tagged(font.embed(self.pdf, characters))
            self.substitutes.append(font)
            names[font] = name

        parts: list[_Part] = []

        for glyph in shaped.glyphs:
            data = glyph.index.to_bytes(2, "big")
            width = state.advance(
                glyph.font.advance(glyph.index), is_space=False
            )
            name = names[glyph.font]

            if parts and parts[-1].font_name == name:
                last = parts.pop()
                data, width = last.data + data, last.width + width

            parts.append(_Part(data, width, name))

        return _Replacement(tuple(parts))


def _font_stack(font: PdfFont) -> FontStack:
    family = BatesFont.SANS

    if font.is_fixed_pitch:
        family = BatesFont.MONO
    elif font.is_serif:
        family = BatesFont.SERIF

    return load_fonts(family, font.is_bold)


def _tagged(font: pikepdf.Object) -> pikepdf.Object:
    """Aynı belgedeki farklı alt kümeler farklı ad taşımalıdır."""
    descendant = font.DescendantFonts[0]
    descriptor = descendant.FontDescriptor
    digest = sha256(descriptor.FontFile2.read_bytes()).digest()
    tag = "".join(
        chr(ord("A") + value % 26) for value in digest[:_SUBSET_TAG_LENGTH]
    )
    base = str(font.BaseFont).rpartition("+")[2]
    name = Name(f"/{tag}+{base}")
    font.BaseFont = descendant.BaseFont = descriptor.FontName = name

    return font


def _is_simple(character: str) -> bool:
    """Özgün font biçimlendirme yapılmadan yazılır: harfleri birleşen, yer
    değiştiren veya sağdan sola akan yazılarda sonuç yanlış görünür."""
    if character.isalpha():
        base = unicodedata.normalize("NFKD", character)[0]

        return unicodedata.name(base, "").startswith(_SIMPLE_SCRIPTS)

    return (
        unicodedata.category(character)[0] not in "MC"
        and unicodedata.bidirectional(character) not in _RIGHT_TO_LEFT
    )


def _shape(fonts: FontStack, text: str) -> ShapedText:
    try:
        shaped = fonts.shape(text)
    except BatesError as error:
        raise EditRefused("unsupported_character") from error

    if shaped.has_right_to_left or any(
        glyph.y or len(glyph.text) != 1 for glyph in shaped.glyphs
    ):
        # Kaydırılmış işaretler ve birleşik harfler düz diziyle yazılamaz.
        raise EditRefused("complex_script")

    return shaped


def fixed_from(selected: Sequence[Glyph]) -> int:
    """Seçimin bulunduğu işlemde, yeni metinle birlikte kaymayan ilk öğe:
    seçimden sonraki sütun arası."""
    elements = selected[0].show.elements
    last = max(glyph.element for glyph in selected)

    return next(
        (
            index
            for index, element in enumerate(elements)
            if index > last
            and isinstance(element, float)
            and abs(element) >= _COLUMN_GAP
        ),
        len(elements),
    )


def _show_patch(
    selected: Sequence[Glyph], replacement: _Replacement | None
) -> Patch:
    """`replacement` yoksa seçim önceki işlemden sürüyordur: seçilen harfler
    silinir, işlemin kalanı yerinde durur."""
    show = selected[0].show
    state = show.state
    size = state.font.code_size
    removed = {glyph.place for glyph in selected}
    first = min(removed)
    before: list[bytes | float] = []
    after: list[bytes | float] = []
    fixed: list[bytes | float] = []
    first_fixed = fixed_from(selected)

    for index, element in enumerate(show.elements):
        if index >= first_fixed:
            target = fixed
        else:
            target = before if index <= first[0] else after

        if isinstance(element, float):
            # Seçimin içindeki harf araları seçimle birlikte gider.
            if not first[0] < index < max(removed)[0]:
                target.append(element)

            continue

        if index != first[0]:
            target.append(_without(element, index, removed, size))
            continue

        before.append(element[: first[1]])
        after.append(
            _without(element[first[1] :], index, removed, size, first[1])
        )

    dropped = sum(
        element / 1000 * state.size * state.scale
        for index, element in enumerate(show.elements)
        if isinstance(element, float)
        and first[0] < index < max(removed)[0]
    )
    old_width = sum(glyph.advance for glyph in selected) - dropped
    unit = state.size * state.scale / 1000

    if replacement is None:
        replacement = _Replacement()
        after.insert(0, -old_width / unit if unit else 0)
    else:
        # Kalem, sütun arasında veya işlemin sonunda eski yerine döner:
        # ondan sonra yazılan hiçbir metin kaymaz.
        after.append((replacement.width - old_width) / unit if unit else 0)

    data = _show_operators(show, before, replacement, [*after, *fixed])

    return show.instruction.replaced_by(data)


def _without(
    data: bytes,
    element: int,
    removed: set[tuple[int, int]],
    size: int,
    offset: int = 0,
) -> bytes:
    return b"".join(
        data[at : at + size]
        for at in range(0, len(data), size)
        if (element, offset + at) not in removed
    )


def _show_operators(
    show: TextShow,
    before: list[bytes | float],
    replacement: _Replacement,
    after: list[bytes | float],
) -> bytes:
    state, operator = show.state, show.instruction.operator
    lines = []

    if operator == '"':
        lines.append(
            b"%s Tw %s Tc"
            % (_number(state.word_spacing), _number(state.char_spacing))
        )

    if operator in ("'", '"'):
        lines.append(b"T*")

    if all(not part.font_name for part in replacement.parts):
        data = [part.data for part in replacement.parts]
        lines.append(_array([*before, *data, *after]))
    else:
        size = _number(state.size)
        lines.append(_array(before))
        lines += [
            b"%s %s Tf %s"
            % (part.font_name.encode(), size, _array([part.data]))
            for part in replacement.parts
        ]
        lines.append(
            b"%s %s Tf %s"
            % (Name(state.font_name).unparse(), size, _array(after))
        )

    return b" ".join(line for line in lines if line)


def _array(elements: Iterable[bytes | float]) -> bytes:
    merged: list[bytes | float] = []

    for element in elements:
        if not element or element == 0:
            continue

        if (
            isinstance(element, bytes)
            and merged
            and isinstance(merged[-1], bytes)
        ):
            merged[-1] += element
        else:
            merged.append(element)

    body = b" ".join(
        b"<%s>" % element.hex().encode()
        if isinstance(element, bytes)
        else _number(element)
        for element in merged
    )

    return b"[%s] TJ" % body if body else b""


def _inverse(matrix: Matrix) -> Matrix:
    try:
        return invert(matrix)
    except ValueError as error:
        raise EditRefused("singular_matrix") from error


# Yazma


def write_scope(
    pdf: pikepdf.Pdf,
    content: PageContent,
    scope: Scope,
    patches: list[Patch],
    additions: dict[str, dict[str, pikepdf.Object]],
) -> None:
    """İçteki form kopyalanır, onu çizen `Do` kopyayı gösterir; bu,
    sayfanın kendi içeriğine kadar yinelenir."""
    _require_sound(content)
    content.changes[scope] = patches
    current = content.scopes[scope]
    resources = _extended(current.resources, additions)

    if not scope:
        _write_page(pdf, content, patches, resources)
        return

    form = current.container
    copy = pdf.make_stream(current.source.patched(patches))

    for key, value in form.stream_dict.items():
        if key not in ("/Length", "/Filter", "/DecodeParms"):
            copy.stream_dict[key] = value

    copy.stream_dict["/Resources"] = resources
    parent = scope[:-1]
    name = _new_name(content, parent, "/XObject", "Fm")
    call = content.scopes[parent].instructions[scope[-1]]
    write_scope(
        pdf,
        content,
        parent,
        [call.replaced_by(_do(name))],
        {"/XObject": {name: copy}},
    )


def _write_page(
    pdf: pikepdf.Pdf,
    content: PageContent,
    patches: list[Patch],
    resources: Dictionary,
) -> None:
    page, source = pdf.pages[content.index], content.scopes[()].source

    try:
        parts = source.patched_parts(patches)
        streams = [
            old if data is None else pdf.make_stream(data)
            for old, data in zip(content_streams(page), parts)
        ]
    except DamagedContentError:
        # İşlem iki akışa bölünmüş: hepsi tek akışta birleşir.
        streams = [pdf.make_stream(source.patched(patches))]

    # Akışlar ve kaynak sözlüğü başka sayfalarla paylaşılıyor olabilir;
    # eskileri değişmez.
    page.obj.Contents = streams[0] if len(streams) == 1 else Array(streams)
    page.obj.Resources = resources


def _extended(
    resources: Dictionary, additions: dict[str, dict[str, pikepdf.Object]]
) -> Dictionary:
    result = Dictionary(dict(resources.items()))

    for category, items in additions.items():
        if items:
            result[category] = Dictionary(
                {**dict(resources.get(category, {}).items()), **items}
            )

    return result


def _new_name(
    content: PageContent,
    scope: Scope,
    category: str,
    prefix: str,
    taken: Iterable[str] = (),
) -> str:
    used = {*content.scopes[scope].resources.get(category, {}), *taken}
    number = 1

    while f"/{prefix}{number}" in used:
        number += 1

    return f"/{prefix}{number}"


def _do(name: str) -> bytes:
    return b"%s Do" % name.encode()


def numbers(values: Iterable[float]) -> bytes:
    return b" ".join(_number(value) for value in values)


def _number(value: float) -> bytes:
    # Görsel matrisindeki yuvarlama görselin boyutuyla çarpılır.
    text = f"{value:.8f}".rstrip("0").rstrip(".")

    return (text if text not in ("", "-0") else "0").encode()
