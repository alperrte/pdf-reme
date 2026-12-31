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

_WIDTH_TOLERANCE = 0.02
# Simgesel tabloların tek baytlık kodları yerleştirdiği alanlar.
_SYMBOL_BASES = (0xF000, 0x0000, 0xF100, 0xF200)
_CID_BYTES = 2
_VARIANT_MARK = "."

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

        return None if glyph is None else _glyph_text(self._program, glyph)

    def shows(self, code: int, text: str, width: float) -> bool:
        """Kodun bu metni gerçekten çizdiği programdan kanıtlanıyor mu?"""
        glyph = self._glyph(code)

        if glyph is None:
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
        own_text = self.text(code)

        return own_text is not None and not same_text(own_text, text)

    @cached_property
    def _program(self) -> FontProgram | None:
        return self._load()

    @cached_property
    def _glyph_of(self) -> _GlyphOf | None:
        return self._program and self._finder(self._program)

    def _glyph(self, code: int) -> int | None:
        try:
            # 0, "harf yok" işaretidir.
            return (self._glyph_of and self._glyph_of(code)) or None
        except PROGRAM_ERRORS:
            return None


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


def simple_glyphs(
    encoding: FontEncoding, *, is_symbolic: bool
) -> Callable[[FontProgram], _GlyphOf]:
    """Tek baytlık fontun kodundan harf sırasına (9.6.6)."""

    def finder(program: FontProgram) -> _GlyphOf:
        if isinstance(program, SfntProgram):
            return _truetype_finder(program, encoding, is_symbolic)

        by_text = {
            text: glyph for glyph, text in reversed(list(_plain_names(program)))
        }

        def find(code: int) -> int | None:
            name = encoding.names.get(code)

            if name is None and code not in encoding.texts:
                name = (
                    program.encoding.get(code)
                    if encoding.is_built_in
                    else None
                )

            if name is not None:
                return program.glyph_by_name(name)

            return by_text.get(encoding.texts.get(code))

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
            )

        for base in _SYMBOL_BASES:
            if glyph := symbol.get(base + code):
                return glyph

        return mac.get(code)

    return find


def composite_glyphs(
    cid_map: bytes | None,
) -> Callable[[FontProgram], _GlyphOf]:
    """CID'den harf sırasına. `cid_map`: `/CIDToGIDMap` akışı; None ise ikisi
    aynıdır."""

    def finder(program: FontProgram) -> _GlyphOf:
        if isinstance(program, CffProgram):
            return program.glyph_of_cid

        if cid_map is None:
            return lambda cid: cid

        return lambda cid: int.from_bytes(
            cid_map[_CID_BYTES * cid : _CID_BYTES * (cid + 1)]
        )

    return finder
