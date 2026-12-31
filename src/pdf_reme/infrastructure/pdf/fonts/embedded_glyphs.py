"""Karakter kodunun gömülü font programında çizdiği harf.

Kod, harf sırası ve metin ayrı şeylerdir. Harfin programda bulunması metnini
kanıtlamaz: metin yalnızca programın kendi adlarından veya Unicode tablosundan
gelir; ikisi çelişirse bilinmiyor sayılır."""

import unicodedata
from collections.abc import Callable, Iterator
from functools import cached_property

from pdf_reme.infrastructure.pdf.fonts.cff import CffProgram
from pdf_reme.infrastructure.pdf.fonts.encodings import (
    ENCODINGS,
    FontEncoding,
    glyph_name_text,
    readable_text,
)
from pdf_reme.infrastructure.pdf.fonts.font_program import FontProgram
from pdf_reme.infrastructure.pdf.fonts.font_stream import PROGRAM_ERRORS
from pdf_reme.infrastructure.pdf.fonts.sfnt import (
    MAC_CMAP,
    SYMBOL_CMAP,
    SfntProgram,
)
from pdf_reme.infrastructure.pdf.fonts.type1 import Type1Program

_WIDTH_TOLERANCE = 0.02
# Simgesel tabloların tek baytlık kodları yerleştirdiği alanlar.
_SYMBOL_BASES = (0xF000, 0x0000, 0xF100, 0xF200)
_CID_BYTES = 2
_VARIANT_MARK = "."
_RAISED_OR_LOWERED = ("<super>", "<sub>")
_NOTDEF = ".notdef"
# Program okunuyor ve kodun harfi olmadığını söylüyor. None ise bilinmiyor.
_NO_GLYPH = -1

_GlyphOf = Callable[[int], int | None]


def same_text(first: str, second: str) -> bool:
    """"ﬁ" ile "fi" aynı harfin iki yazılışıdır; çelişki değildir."""
    return unicodedata.normalize("NFKC", first) == unicodedata.normalize(
        "NFKC", second
    )


class EmbeddedGlyphs:
    """Program ancak bir harfi sorulunca açılır: çoğu fontta belgenin kendi
    tabloları yeter."""

    def __init__(
        self,
        load: Callable[[], FontProgram | None],
        finder: Callable[[FontProgram], _GlyphOf],
    ) -> None:
        self._load = load
        self._finder = finder

    def text(self, code: int) -> str | None:
        glyph = self._glyph(code)

        if glyph is None or glyph == _NO_GLYPH:
            return None

        return _glyph_text(self._program, glyph)

    def shows(self, code: int, text: str, width: float) -> bool:
        """Kodun bu metni gerçekten çizdiği programdan kanıtlanıyor mu?"""
        glyph = self._glyph(code)

        if (
            glyph is None
            or glyph == _NO_GLYPH
            or _is_variant(self._program, glyph, text)
        ):
            return False

        advance = self._program.advance(glyph)
        own_text = _glyph_text(self._program, glyph)

        return (
            own_text is not None
            and same_text(own_text, text)
            and advance is not None
            and abs(advance - width) <= _WIDTH_TOLERANCE
            and self._program.is_blank(glyph) == text.isspace()
        )

    def contradicts(self, code: int, text: str) -> bool:
        """Kodun bu metni çizmediği veya başka biçimde (üst simge, küçük
        büyük harf) çizdiği programdan biliniyor mu?"""
        glyph = self._glyph(code)

        if glyph is None:
            return False

        if glyph == _NO_GLYPH:
            # Harfsiz kod boşluk yerine kullanılabilir; "harf yok" kutusu
            # çizilmiyorsa.
            return not (text.isspace() and self._is_notdef_blank)

        if _is_variant(self._program, glyph, text):
            return True

        own_text = _glyph_text(self._program, glyph)

        if own_text is not None:
            return not same_text(own_text, text)

        return self._is_drawn_differently(glyph, text)

    def drawing(self, code: int) -> object:
        """Aynı şekli çizen kodlarda eşit olan değer. Çizimi bilinmeyen kod
        yalnızca kendisine eşittir."""
        glyph = self._glyph(code)

        if glyph is None or glyph == _NO_GLYPH:
            return code

        if not self._program.is_blank(glyph):
            return self._program.drawing(glyph)

        # Dar ve olağan boşluk ayrı şekillerdir. Ölçüsü de okunamayan harfin
        # boş olduğu bilinmiyor.
        advance = self._program.advance(glyph)

        return code if advance is None else advance

    def _is_drawn_differently(self, glyph: int, text: str) -> bool:
        """Program aynı karakter için başka bir şekil mi gösteriyor? Alt küme
        fontunda içi boşaltılmış harf bir şey kanıtlamaz."""
        program = self._program

        if len(text) != 1:
            return False

        listed = (
            program.unicode_cmap.get(ord(text))
            if isinstance(program, SfntProgram)
            else self._named_glyphs.get(text)
        )

        return (
            listed is not None
            and not program.is_blank(listed)
            and program.drawing(listed) != program.drawing(glyph)
        )

    @cached_property
    def _program(self) -> FontProgram | None:
        return self._load()

    @cached_property
    def _glyph_of(self) -> _GlyphOf | None:
        return self._program and self._finder(self._program)

    @cached_property
    def _named_glyphs(self) -> dict[str, int]:
        return {text: glyph for glyph, text in _plain_names(self._program)}

    @cached_property
    def _is_notdef_blank(self) -> bool:
        named = self._program.glyph_by_name(_NOTDEF)

        return self._program.is_blank(named or 0)

    def _glyph(self, code: int) -> int | None:
        try:
            glyph = self._glyph_of and self._glyph_of(code)
        except PROGRAM_ERRORS:
            return None

        if glyph is None:
            return None

        # Type 1 harflerinin sırası yoktur; ilk harf gerçek bir harf olabilir.
        first = 0 if isinstance(self._program, Type1Program) else 1

        if (
            not first <= glyph < self._program.glyph_count
            or self._program.glyph_name(glyph) == _NOTDEF
        ):
            return _NO_GLYPH

        return glyph


def _glyph_text(program: FontProgram, glyph: int) -> str | None:
    name = program.glyph_name(glyph)
    named = name and glyph_name_text(name)

    if not isinstance(program, SfntProgram):
        return named or None

    characters = [
        text
        for text in program.unicode_of_glyph.get(glyph, ())
        if readable_text(text)
    ]

    if not characters:
        return named or None

    if all(same_text(characters[0], other) for other in characters):
        return characters[0]

    # Aynı şekli paylaşan karakterleri ancak harfin adı ayırır.
    return named if named in characters else None


def _is_variant(program: FontProgram, glyph: int, text: str) -> bool:
    """"a.sc", "one.oldstyle" ve "twosuperior" düz "a", "1" ve "2" değildir;
    belgenin tablosu onları düz harf gibi yazabilir."""
    name = program.glyph_name(glyph)

    if not name or unicodedata.normalize("NFKC", text) != text:
        return False

    return _VARIANT_MARK in name or any(
        unicodedata.decomposition(character).startswith(_RAISED_OR_LOWERED)
        for character in glyph_name_text(name) or ""
    )


def simple_glyphs(
    encoding: FontEncoding, *, is_symbolic: bool
) -> Callable[[FontProgram], _GlyphOf]:
    """Tek baytlık fontun kodundan harf sırasına (9.6.6)."""

    def finder(program: FontProgram) -> _GlyphOf:
        if isinstance(program, SfntProgram):
            return _truetype_finder(program, encoding, is_symbolic)

        if isinstance(program, CffProgram) and program.is_cid:
            # Harflerin adı yoktur; kodun hangisini çizdiği bilinemez.
            return lambda code: None

        by_text = {
            text: glyph for glyph, text in reversed(list(_plain_names(program)))
        }
        spellings = {unicodedata.normalize("NFKC", text) for text in by_text}

        def find(code: int) -> int | None:
            name = encoding.names.get(code)

            if name is None and code not in encoding.texts:
                name = (
                    program.encoding.get(code)
                    if encoding.is_built_in
                    else None
                )

            if name is not None:
                glyph = program.glyph_by_name(name)

                return _NO_GLYPH if glyph is None else glyph

            text = encoding.texts.get(code)

            if text is None:
                return _NO_GLYPH if encoding.is_built_in else None

            if text in by_text:
                return by_text[text]

            # Aynı harfin başka yazılışı varsa görüntüleyici onu çizebilir.
            is_known = unicodedata.normalize("NFKC", text) in spellings

            return None if is_known else _NO_GLYPH

        return find

    return finder


def _plain_names(
    program: FontProgram,
) -> Iterator[tuple[int, str]]:
    for glyph in range(program.glyph_count):
        name = program.glyph_name(glyph)

        if name and _VARIANT_MARK not in name:
            text = glyph_name_text(name)

            if text is not None:
                yield glyph, text


def _truetype_finder(
    program: SfntProgram, encoding: FontEncoding, is_symbolic: bool
) -> _GlyphOf:
    symbol, mac = program.cmap(SYMBOL_CMAP), program.cmap(MAC_CMAP)
    mac_codes = {
        text: code for code, text in ENCODINGS["/MacRomanEncoding"].items()
    }

    def find(code: int) -> int | None:
        if not is_symbolic:
            text = encoding.texts.get(code)

            if text is None or len(text) != 1:
                return None

            return (
                program.unicode_cmap.get(ord(text))
                or mac.get(mac_codes.get(text, -1))
                or program.glyph_by_name(encoding.names.get(code, ""))
                # Beklenen tablo yoksa görüntüleyiciler başka yollar dener.
                or (_NO_GLYPH if program.unicode_cmap and not symbol else None)
            )

        for base in _SYMBOL_BASES:
            if glyph := symbol.get(base + code):
                return glyph

        if glyph := mac.get(code):
            return glyph

        is_complete = (symbol or mac) and not program.unicode_cmap

        return _NO_GLYPH if is_complete else None

    return find


def composite_glyphs(
    cid_map: bytes | None,
) -> Callable[[FontProgram], _GlyphOf]:
    """CID'den harf sırasına. `cid_map`: `/CIDToGIDMap` akışı; None ise ikisi
    aynıdır."""

    def finder(program: FontProgram) -> _GlyphOf:
        if isinstance(program, CffProgram):

            def find(cid: int) -> int:
                glyph = program.glyph_of_cid(cid)

                return _NO_GLYPH if glyph is None else glyph

            return find

        if cid_map is None:
            return lambda cid: cid

        return lambda cid: int.from_bytes(
            cid_map[_CID_BYTES * cid : _CID_BYTES * (cid + 1)]
        )

    return finder
