"""Karakter kodlarını metne ve genişliğe, metni de kanıtlanabilen kodlara
çevirir.

Tek baytlık fontlar ile iki baytlık `Identity-H` fontları okunur. Öbür
CMap'ler ve dikey yazı desteklenmez; onlarla yazılan metin çözülmemiş olarak
bildirilir."""

import math
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

from pikepdf import Array, Dictionary, Name, Object, Stream

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.text import Unresolved
from pdf_reme.infrastructure.pdf.content.budget import ContentBudget
from pdf_reme.infrastructure.pdf.fonts.bundled_fonts import (
    StandardFont,
    standard_font,
)
from pdf_reme.infrastructure.pdf.fonts.embedded_glyphs import (
    EmbeddedGlyphs,
    composite_glyphs,
    same_text,
    simple_glyphs,
)
from pdf_reme.infrastructure.pdf.fonts.encodings import (
    ENCODINGS,
    STANDARD,
    FontEncoding,
    glyph_name_text,
    readable_text,
)
from pdf_reme.infrastructure.pdf.fonts.font_program import (
    FONT_FILES,
    FontProgram,
    load_program,
)
from pdf_reme.infrastructure.pdf.fonts.font_stream import open_font_stream
from pdf_reme.infrastructure.pdf.fonts.font_style import FontStyle
from pdf_reme.infrastructure.pdf.fonts.unicode_map import (
    UnicodeMap,
    read_unicode_map,
)
from pdf_reme.infrastructure.pdf.pypdf_errors import PDF_READ_ERRORS

_GLYPH_SPACE = 1000
_SIMPLE_FONTS = (Name.Type1, Name.TrueType, Name.MMType1, Name.Type3)
_SYMBOLIC, _NONSYMBOLIC = 1 << 2, 1 << 5
# Kodları harf değil işaret çizen standart fontlar.
_PICTORIAL_FONTS = ("Symbol", "ZapfDingbats")
_FIXED_PITCH, _SERIF = 1 << 0, 1 << 1
_ITALIC, _FORCE_BOLD = 1 << 6, 1 << 18
_BOLD_WEIGHT = 600
_BOLD_WORDS, _ITALIC_WORDS = ("bold", "black", "heavy"), ("italic", "oblique")
_SERIF_NAMES, _FIXED_PITCH_NAMES = ("times",), ("courier",)
_SUBSET_MARK = "+"
# Her görüntüleyicinin gömülü olmayan font için de çizebildiği karakterler.
_COMMON_CHARACTERS = frozenset(
    character
    for table in (ENCODINGS["/WinAnsiEncoding"], ENCODINGS[STANDARD])
    for character in table.values()
)
_LAST_SIMPLE_CODE = 0xFF
# İki baytlık her CID için iki bayt.
_MAX_CID_MAP_BYTES = 128 * 1024
_WORD_SPACE = b" "
_DEFAULT_CID_WIDTH = 1000
# Yüksekliği yazmayan veya bozuk yazan fontlarda alışılmış değerler.
_DEFAULT_ASCENT, _DEFAULT_DESCENT = 0.75, -0.25
_MAX_ASCENT, _MIN_DESCENT = 3.0, -2.0
_NO_REASON: frozenset[EditabilityReason] = frozenset()
_UNKNOWN_CHARACTER = frozenset({EditabilityReason.UNKNOWN_CHARACTER})
_CONFLICT = frozenset({EditabilityReason.CONFLICTING_UNICODE})

# Bazı üreticilerin tabloda boşluğun karşılığı olarak yazdığı karakterler.
_WRITTEN_FOR_SPACE = ("\t", "\n", "\r")

# Okunamayan `/ToUnicode` tablosunun nedeni. Bozuk tablo, yalnızca kodu
# eksik olandan fontun da bildirilmesiyle ayrılır.
_MAP_REASONS = {
    Unresolved.UNKNOWN: _UNKNOWN_CHARACTER
    | {EditabilityReason.UNSUPPORTED_FONT},
    Unresolved.UNSUPPORTED: frozenset({EditabilityReason.UNSUPPORTED_FONT}),
}

_Text = tuple[str | Unresolved, frozenset[EditabilityReason]]
_WidthOf = Callable[[int], float | None]

_NO_STYLE = FontStyle()


@dataclass(frozen=True, slots=True)
class Character:
    code: bytes
    text: str | Unresolved
    # Yazı boyutuna oranla ilerleme. None: belgede bulunamadı; sonraki
    # harflerin yeri hesaplanamaz.
    width: float | None
    reasons: frozenset[EditabilityReason]

    @property
    def is_word_space(self) -> bool:
        """`Tw` yalnızca tek baytlık 32 koduna uygulanır (9.3.3)."""
        return self.code == _WORD_SPACE


class Font:
    def __init__(
        self,
        code_length: int,
        encoding: FontEncoding,
        unicode_map: UnicodeMap | Unresolved | None,
        width: _WidthOf,
        extents: tuple[float, float],
        *,
        glyphs: EmbeddedGlyphs | None = None,
        style: FontStyle = _NO_STYLE,
        reasons: frozenset[EditabilityReason] = _NO_REASON,
    ) -> None:
        """`glyphs`: gömülü programın harfleri; font gömülü değilse None."""
        self.style = style
        self._glyphs = glyphs
        self.ascent, self.descent = extents
        self._code_length = code_length
        self._encoding = encoding
        self._unicode_map = unicode_map
        self._width = width
        self._reasons = reasons
        self._characters: dict[bytes, Character] = {}

    def characters(self, data: bytes) -> Iterator[Character] | None:
        """Metnin kodları sırasıyla. Kod uzunluğuna bölünmeyen metnin
        karakter sınırları belirsizdir: None."""
        length = self._code_length

        if len(data) % length:
            return None

        return (
            self._character(data[start : start + length])
            for start in range(0, len(data), length)
        )

    def encode(
        self,
        text: str,
        seen: Iterable[bytes],
        selected: frozenset[bytes] = frozenset(),
    ) -> tuple[Character, ...] | None:
        """Metnin bu fonttaki kodları; bir harfin bile doğru çizileceği
        kanıtlanamıyorsa None. `seen`: sayfada bu fontla yazılmış ve okunmuş
        kodlar, yeğlenme sırasıyla. `selected`: onlardan değiştirilecek metinde
        bulunanlar."""
        drawn: dict[str, list[Character]] = {}

        # Sayfada zaten çizilmiş kod, yeni bir koda yeğlenir.
        for code in seen:
            character = self._character(code)

            if not self._is_usable(character):
                continue

            if self._glyphs and self._glyphs.contradicts(
                int.from_bytes(code), character.text
            ):
                # Harfin seçimdeki biçimi sessizce düz harfe çevrilmez.
                if code in selected and character.text in text:
                    return None

                continue

            drawn.setdefault(character.text, []).append(character)

        by_text: dict[str, Character] = {}

        for wanted in set(text):
            character = (
                self._preferred(drawn[wanted], selected)
                if wanted in drawn
                else self._unseen(wanted)
            )

            if character is None:
                return None

            by_text[wanted] = character

        return tuple(by_text[wanted] for wanted in text)

    def _preferred(
        self, characters: list[Character], selected: frozenset[bytes]
    ) -> Character | None:
        """Aynı harfin sayfada çizilmiş kodlarından biri. Kodlar ayrı şekiller
        çiziyorsa (küçük büyük harf gibi) seçimdeki, o da yoksa düz harf olduğu
        kanıtlanan kod kullanılır."""
        used = [item for item in characters if item.code in selected]
        candidates = used or characters

        if self._glyphs is None or len(candidates) == 1:
            return candidates[0]

        numbers = [int.from_bytes(item.code) for item in candidates]

        if len({self._glyphs.drawing(number) for number in numbers}) == 1:
            return candidates[0]

        if used:
            return None

        return next(
            (
                item
                for number, item in zip(numbers, candidates, strict=True)
                if self._glyphs.shows(number, item.text, item.width)
            ),
            None,
        )

    def _is_usable(self, character: Character) -> bool:
        return (
            isinstance(character.text, str)
            and not character.reasons
            and bool(character.width)
        )

    def _unseen(self, wanted: str) -> Character | None:
        # Alt küme fontunun tablosu, içinde bulunmayan harfleri de sayabilir.
        # İki baytlık fontta kod adayı sayısı da sınırsızdır; yalnızca
        # sayfada görülen kodlar kullanılır.
        if self._code_length != 1:
            return None

        for number in range(_LAST_SIMPLE_CODE + 1):
            character = self._character(bytes([number]))

            if (
                character.text == wanted
                and self._is_usable(character)
                and self._is_drawn(number, character)
            ):
                return character

        return None

    def _is_drawn(self, number: int, character: Character) -> bool:
        if self._glyphs is None:
            return (
                character.text in _COMMON_CHARACTERS
                and number in self._encoding.texts
            )

        return self._glyphs.shows(number, character.text, character.width)

    def _character(self, code: bytes) -> Character:
        character = self._characters.get(code)

        if character is None:
            character = self._read(code)
            self._characters[code] = character

        return character

    def _read(self, code: bytes) -> Character:
        number = int.from_bytes(code)
        text, reasons = self._text(code, self._encoding.texts.get(number))

        return Character(
            code, text, self._width(number), self._reasons | reasons
        )

    def _text(self, code: bytes, encoded: str | None) -> _Text:
        """Tablo kodlamadan önce gelir (9.10.2). Kodlama, tablonun hiç
        anmadığı kodu tamamlar; tablonun yazdığını düzeltmez."""
        if isinstance(self._unicode_map, Unresolved):
            # Kodlamayla çelişip çelişmediği bilinmez; o da kullanılmaz.
            return self._unicode_map, _MAP_REASONS[self._unicode_map]

        mapped = self._unicode_map and self._unicode_map.text(code)

        if mapped is None or _same_space(mapped, encoded):
            text = encoded
        else:
            text = readable_text(mapped)

        if text is None and mapped is None:
            text = self._program_text(int.from_bytes(code))

        if text is None:
            return Unresolved.UNKNOWN, _UNKNOWN_CHARACTER

        if encoded and not same_text(text, encoded):
            return Unresolved.UNKNOWN, _CONFLICT

        return text, _NO_REASON

    def _program_text(self, number: int) -> str | None:
        """Belgenin hiç anmadığı kodun metnini fontun kendisi söyler. Adı
        yazılıp karşılığı bilinmeyen kod buraya bırakılmış değildir."""
        if (
            self._glyphs is None
            or not self._encoding.is_built_in
            or number in self._encoding.names
        ):
            return None

        return self._glyphs.text(number)


def read_font(
    font: Object, budget: ContentBudget
) -> Font | EditabilityReason:
    """Karakter sınırları veya genişlikleri okunamayan font için nedenini
    verir."""
    try:
        if font.get("/Subtype") == Name.Type0:
            return _composite_font(font, budget)

        if font.get("/Subtype") in _SIMPLE_FONTS:
            return _simple_font(font, budget)
    except PDF_READ_ERRORS:
        pass

    return EditabilityReason.UNSUPPORTED_FONT


def _same_space(mapped: str, encoded: str | None) -> bool:
    """Bazı üreticiler boşluğun karşılığını sekme veya satır sonu yazar."""
    return encoded == " " and mapped in _WRITTEN_FOR_SPACE


def _simple_font(
    font: Object, budget: ContentBudget
) -> Font | EditabilityReason:
    descriptor = font.get("/FontDescriptor", Dictionary())
    standard = standard_font(str(font.get("/BaseFont", "")))
    encoding = _encoding(font, descriptor, budget)
    is_type3 = font.get("/Subtype") == Name.Type3

    if "/Widths" in font:
        widths = _simple_widths(font, descriptor, budget)
        extents = _extents(descriptor)
    elif standard is not None and not is_type3:
        widths = _standard_widths(standard, encoding.texts)
        extents = (standard.ascent, standard.descent)
    else:
        return EditabilityReason.UNSUPPORTED_FONT

    if is_type3:
        # Harfleri kendi koordinat uzayında çizilir.
        a, b, c, d, _, _ = (float(value) for value in font.FontMatrix)

        if b or c:
            return EditabilityReason.UNSUPPORTED_FONT

        widths = {
            code: width * _GLYPH_SPACE * a for code, width in widths.items()
        }
        extents = _type3_extents(font.FontBBox, d)

    return Font(
        1,
        encoding,
        _unicode_map(font, budget),
        widths.get,
        extents,
        glyphs=_embedded(
            descriptor,
            budget,
            simple_glyphs(
                encoding,
                is_symbolic=font.get("/Subtype") == Name.TrueType
                and encoding.is_built_in,
            ),
        ),
        style=_style(font, descriptor),
        reasons=frozenset({EditabilityReason.UNSUPPORTED_FONT})
        if is_type3
        else _NO_REASON,
    )


def _composite_font(
    font: Object, budget: ContentBudget
) -> Font | EditabilityReason:
    if font.get("/Encoding") == Name("/Identity-V"):
        return EditabilityReason.UNSUPPORTED_WRITING_MODE

    if font.get("/Encoding") != Name("/Identity-H"):
        return EditabilityReason.UNSUPPORTED_FONT

    descendant = font.DescendantFonts[0]
    descriptor = descendant.get("/FontDescriptor", Dictionary())
    cid_map = descendant.get("/CIDToGIDMap")

    if isinstance(cid_map, Stream):
        decoded = open_font_stream(
            cid_map, _MAX_CID_MAP_BYTES, budget, "font_program_bytes"
        )

        if decoded.is_damaged:
            return EditabilityReason.UNSUPPORTED_FONT

        cid_map = decoded.data
    else:
        cid_map = None

    return Font(
        2,
        FontEncoding({}, is_built_in=True),
        _unicode_map(font, budget),
        _cid_widths(descendant, budget),
        _extents(descriptor),
        glyphs=_embedded(descriptor, budget, composite_glyphs(cid_map)),
        style=_style(font, descriptor),
    )


def _embedded(
    descriptor: Object,
    budget: ContentBudget,
    finder: Callable[[FontProgram], Callable[[int], int | None]],
) -> EmbeddedGlyphs | None:
    if not any(key in descriptor for key in FONT_FILES):
        return None

    return EmbeddedGlyphs(lambda: load_program(descriptor, budget), finder)


def _style(font: Object, descriptor: Object) -> FontStyle:
    name = str(font.get("/BaseFont", "")).removeprefix("/")
    name = name.rpartition(_SUBSET_MARK)[2]
    lower = name.lower()
    flags = int(descriptor.get("/Flags", 0))
    weight = _number(descriptor.get("/FontWeight")) or 0

    return FontStyle(
        name=name,
        is_serif=bool(flags & _SERIF) or lower.startswith(_SERIF_NAMES),
        is_fixed_pitch=bool(flags & _FIXED_PITCH)
        or lower.startswith(_FIXED_PITCH_NAMES),
        is_bold=bool(flags & _FORCE_BOLD)
        or weight >= _BOLD_WEIGHT
        or any(word in lower for word in _BOLD_WORDS),
        is_italic=bool(flags & _ITALIC)
        or any(word in lower for word in _ITALIC_WORDS),
    )


def _unicode_map(
    font: Object, budget: ContentBudget
) -> UnicodeMap | Unresolved | None:
    stream = font.get("/ToUnicode")

    return None if stream is None else read_unicode_map(stream, budget)


def _encoding(
    font: Object, descriptor: Object, budget: ContentBudget
) -> FontEncoding:
    """Kodlamanın kendisinin söylediği metin. Gömülü fontun yerleşik
    kodlamasına bırakılan kodlar tabloda yer almaz."""
    value = font.get("/Encoding")
    flags = int(descriptor.get("/Flags", 0))
    is_nonsymbolic = bool(flags & _NONSYMBOLIC)
    is_symbolic = bool(flags & _SYMBOLIC) and not is_nonsymbolic
    is_embedded = any(key in descriptor for key in FONT_FILES)
    # Alt küme fontunun adı `ABCDEF+Symbol` biçimindedir (9.6.4).
    name = str(font.get("/BaseFont", "")).removeprefix("/")
    is_pictorial = name.rpartition(_SUBSET_MARK)[2] in _PICTORIAL_FONTS

    if isinstance(value, Name):
        return FontEncoding(
            {} if is_pictorial else ENCODINGS.get(str(value), {})
        )

    is_truetype = font.get("/Subtype") == Name.TrueType

    if is_truetype and is_symbolic:
        # Simgesel TrueType fontta sözlük biçimli kodlama yok sayılır
        # (9.6.6.4).
        return FontEncoding({}, is_built_in=True)

    base = None if value is None else value.get("/BaseEncoding")
    is_built_in = False

    if is_pictorial:
        table = {}
        is_built_in = base is None
    elif is_truetype and is_nonsymbolic and value is not None:
        # Sözlüğün boş bıraktığı kodlar standart kodlamadan gelir (9.6.6.4).
        table = ENCODINGS[STANDARD] | ENCODINGS.get(str(base), {})
    elif base is not None:
        table = ENCODINGS.get(str(base), {})
    elif (
        is_embedded or is_symbolic or font.get("/Subtype") == Name.Type3
    ):
        table = {}
        is_built_in = True
    else:
        table = ENCODINGS[STANDARD]

    names = {}

    if value is not None and "/Differences" in value:
        names = _differences(value.Differences, budget)

    texts = {code: glyph_name_text(name) for code, name in names.items()}

    return FontEncoding(
        # Karşılığı bilinmeyen ad da kodun eski anlamını siler.
        {
            code: text
            for code, text in (table | texts).items()
            if text is not None
        },
        names,
        is_built_in,
    )


def _differences(
    differences: Array, budget: ContentBudget
) -> dict[int, str]:
    names = {}
    code = 0
    budget.spend("font_entries", len(differences))

    for item in differences:
        if isinstance(item, Name):
            names[code] = str(item).removeprefix("/")
            code += 1
        else:
            code = int(item)

    return names


def _simple_widths(
    font: Object, descriptor: Object, budget: ContentBudget
) -> dict[int, float]:
    """Aralık dışındaki kod için standart 0 der ama görüntüleyiciler font
    dosyasındaki genişliği kullanır; belge açıkça yazmadıkça bilinmez."""
    widths = {}
    missing = _number(descriptor.get("/MissingWidth"))

    if missing is not None:
        widths = dict.fromkeys(
            range(_LAST_SIMPLE_CODE + 1), missing / _GLYPH_SPACE
        )

    budget.spend("font_entries", len(font.Widths))

    for code, value in enumerate(font.Widths, int(font.get("/FirstChar", 0))):
        width = _number(value)

        if width is None:
            widths.pop(code, None)
        else:
            widths[code] = width / _GLYPH_SPACE

    return widths


def _standard_widths(
    font: StandardFont, encoding: dict[int, str]
) -> dict[int, float]:
    return {
        code: font.widths[text]
        for code, text in encoding.items()
        if text in font.widths
    }


def _cid_widths(font: Object, budget: ContentBudget) -> _WidthOf:
    """`/W` dizisi: `c [w …]` tek tek, `ilk son w` aralık olarak verir. Aynı
    koda iki ayrı genişlik verilmişse görüntüleyiciler anlaşamaz; genişlik
    bilinmiyor sayılır."""
    default = _number(font.get("/DW", _DEFAULT_CID_WIDTH))
    singles: dict[int, float | None] = {}
    ranges: list[tuple[int, int, float | None]] = []
    items = iter(font.get("/W", Array()))

    for first in items:
        # Yarım kalan girdi, sayı olmadığı için fontu okunamaz yapar.
        start, second = int(first), next(items, None)
        budget.spend("font_entries")

        if isinstance(second, Array):
            budget.spend("font_entries", len(second))

            for code, value in enumerate(second, start):
                number = _number(value)

                if singles.setdefault(code, number) != number:
                    singles[code] = None
        else:
            ranges.append((start, int(second), _number(next(items, None))))

    ranges.sort(key=lambda item: item[:2])
    starts = [start for start, _, _ in ranges]

    if any(end >= start for (_, end, _), start in zip(ranges, starts[1:], strict=False)):
        raise ValueError("Genişlik aralıkları çakışıyor.")

    def width(code: int) -> float | None:
        values = {singles[code]} if code in singles else set()
        index = bisect_right(starts, code) - 1

        if index >= 0 and code <= ranges[index][1]:
            values.add(ranges[index][2])

        value = values.pop() if values else default

        return None if values or value is None else value / _GLYPH_SPACE

    return width


def _extents(descriptor: Object) -> tuple[float, float]:
    """Taban çizgisine göre üst ve alt sınır. Bazı üreticiler alt sınırı
    işaretsiz yazar."""
    ascent = (_number(descriptor.get("/Ascent")) or 0) / _GLYPH_SPACE
    descent = -abs(_number(descriptor.get("/Descent")) or 0) / _GLYPH_SPACE

    if not 0 < ascent < _MAX_ASCENT or descent < _MIN_DESCENT:
        return _DEFAULT_ASCENT, _DEFAULT_DESCENT

    return ascent, descent


def _type3_extents(box: Array, scale: float) -> tuple[float, float]:
    _, first, _, second = (float(edge) * scale for edge in box)

    # Sıfır kutu "ölçü verilmedi" demektir (9.6.5).
    if first == second:
        return _DEFAULT_ASCENT, _DEFAULT_DESCENT

    return max(first, second), min(first, second)


def _number(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None

    return number if math.isfinite(number) else None
