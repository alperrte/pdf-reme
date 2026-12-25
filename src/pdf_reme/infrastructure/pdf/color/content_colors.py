"""İçerik akışındaki renk işleçlerinin griye çevrilmesi. Renk dışındaki
her bayt aynen kalır."""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from enum import Enum

from pikepdf import Name

from pdf_reme.application.color_mode import ColorMode
from pdf_reme.infrastructure.pdf.color.color_spaces import (
    UnsafeColorError,
    component_count,
    family,
    initial_color,
    is_gray,
)
from pdf_reme.infrastructure.pdf.color.path_shape import is_line_or_symbol

Color = tuple[float, ...]
# (renk uzayı, istenen renkler) → renk başına 0-1 ton
GrayLookup = Callable[[object, Iterable[Color]], dict[Color, float]]

# Taban rengi gri olan desen uzayının kaynaklardaki adı.
GRAY_PATTERN_NAME = "PdfRemeGrayPattern"

# Siyah-beyazda yazı ve çizgi, ancak bundan açıksa beyaz olur; soluk yazı
# kaybolmasın. Zeminin sınırı, orta tonların üzerindeki beyaz yazıyı da
# açık tonların üzerindeki siyah yazıyı da okunur bırakır.
MAX_INK_GRAY = 0.85
MAX_AREA_GRAY = 0.65

_DELIMITER = rb"(?=[\x00\s()<>\[\]{}/%]|$)"
_COMMON = (
    rb"(?P<string>\()"
    rb"|(?P<name>/[^\x00\s()<>\[\]{}/%]*)"
    rb"|<<|(?P<hex><[^<>]*>)"
    rb"|(?P<comment>%[^\r\n]*)"
    rb"|(?P<word>"
)
_COLOR_WORDS = rb"rg|RG|k|K|g|G|cs|CS|scn|SCN|sc|SC|q|Q|BI"
_PAINT_WORDS = rb"|cm|BT|Do|m|re|f\*|f|F|S|s|B\*|B|b\*|b|n"
_GRAY_TOKENS = re.compile(
    _COMMON + rb"(?:" + _COLOR_WORDS + rb")" + _DELIMITER + rb")"
)
_INK_TOKENS = re.compile(
    _COMMON + rb"(?:" + _COLOR_WORDS + _PAINT_WORDS + rb")" + _DELIMITER + rb")"
)
_BEFORE_WORD = frozenset(b"\x00\t\n\x0b\x0c\r ()<>[]{}")
_PLAIN_STRING = re.compile(rb"\((?:[^()\\]+|\\.)*\)", re.DOTALL)
_STRING_MARK = re.compile(rb"\\.|[()]", re.DOTALL)
_MAX_OPERAND_BYTES = 2_000

_FILL_PATH = frozenset({b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"})
_END_PATH = _FILL_PATH | {b"S", b"s", b"n"}

_INLINE_DATA = re.compile(rb"[\x00\s]ID[\x00\s]")
_INLINE_END = re.compile(rb"[\x00\s]EI(?=[\x00\s]|$)")
_INLINE_MASK = re.compile(rb"/(?:IM|ImageMask)\s+true\b")
_INLINE_GRAY = re.compile(rb"/(?:CS|ColorSpace)\s*/(?:G|DeviceGray)\b")
_INLINE_ONE_BIT = re.compile(rb"/(?:BPC|BitsPerComponent)\s+1\b")
# Görsel verisi içindeki rastlantısal EI'nin ardında metin bulunmaz.
_AFTER_INLINE = re.compile(rb"[\x00\s\x20-\x7e]*$")
_AFTER_INLINE_BYTES = 40


class InlineImageError(Exception):
    """Renkli satır içi görsel; önce ayrı bir nesneye taşınmalıdır."""


class _Space:
    """Bir kez okunup içerik boyunca kullanılan renk uzayı."""

    def __init__(self, space) -> None:
        self.value = space
        self.is_pattern = family(space) == "/Pattern"
        # Renksiz desenin rengini veren uzay.
        self.base: _Space | None = None
        self.count = 0

        if not self.is_pattern:
            self.count = component_count(space)
        elif not isinstance(space, Name) and len(space) > 1:
            self.base = _Space(space[1])


_DEVICE_OPERATORS = {
    b"g": _Space(Name.DeviceGray),
    b"rg": _Space(Name.DeviceRGB),
    b"k": _Space(Name.DeviceCMYK),
}


@dataclass
class _State:
    """q/Q ile saklanan durum. Uzay None ise çağırandan gelir."""

    fill: _Space | None = None
    stroke: _Space | None = None
    # Bir birimin, akışın başındaki birim cinsinden uzunluğu.
    scale: float = 1.0


@dataclass(frozen=True)
class _SetColor:
    start: int
    end: int
    space: _Space
    color: Color
    is_stroke: bool
    # Taban renkli desende renkten sonra gelen desen adı ve işleç.
    suffix: bytes | None = None


@dataclass(frozen=True)
class _SetPattern:
    """`text`: aralığın yerine yazılacak işleç; yoksa içerik değişmez."""

    start: int
    end: int
    is_stroke: bool
    text: bytes = b""


@dataclass(frozen=True)
class _PaintNext:
    """`position`dan sonra dolgu rengiyle boyanır. Yol ise `path_end` ve
    `scale` da verilir."""

    position: int
    path_end: int | None = None
    scale: float = 1.0


@dataclass(frozen=True)
class RecoloredContent:
    data: bytes
    # Gri tabanlı desen uzayı kaynaklara eklenmelidir.
    uses_gray_pattern: bool
    # Gri dışında renk, siyah-beyazda ayrıca ara ton bulundu.
    is_changed: bool


class _Mark(Enum):
    SAVE = "q"
    RESTORE = "Q"


def recolor_content(
    data: bytes,
    find_space: Callable[[str], object],
    grays: GrayLookup,
    mode: ColorMode,
    inherits_color: bool,
) -> RecoloredContent:
    """`find_space`: kaynaklardaki renk uzayını adıyla verir."""
    initial = None if inherits_color else _DEVICE_OPERATORS[b"g"]
    is_ink = mode == ColorMode.BLACK_WHITE
    events = _Scanner(data, find_space, is_ink, initial).scan()
    wanted: dict[_Space, set[Color]] = {}

    for event in events:
        if isinstance(event, _SetColor):
            wanted.setdefault(event.space, set()).add(event.color)

    tones = {
        space: grays(space.value, colors) for space, colors in wanted.items()
    }

    return RecoloredContent(
        _rewrite(data, events, tones, is_ink),
        uses_gray_pattern=any(
            isinstance(event, _SetPattern) and event.text for event in events
        ),
        is_changed=any(
            not is_gray(space.value)
            or (is_ink and any(tones[space][color] % 1 for color in colors))
            for space, colors in wanted.items()
        ),
    )


def black_or_white(gray: float, is_area: bool = False) -> float:
    return float(gray > (MAX_AREA_GRAY if is_area else MAX_INK_GRAY))


class _Scanner:
    def __init__(
        self,
        data: bytes,
        find_space: Callable[[str], object],
        is_ink: bool,
        initial: _Space | None,
    ) -> None:
        self._data = data
        self._find_space = find_space
        self._is_ink = is_ink
        self._state = _State(initial, initial)
        self._stack: list[_State] = []
        self._events: list = []
        self._spaces: dict[bytes, _Space] = {}
        self._last_name: re.Match | None = None
        # Son ad, metin veya işlecin bittiği yer.
        self._token_end = 0
        self._before_name = 0
        self._path_start: int | None = None

    def scan(self) -> list:
        data = self._data
        pattern = _INK_TOKENS if self._is_ink else _GRAY_TOKENS
        position = 0

        while match := pattern.search(data, position):
            position = match.end()
            kind = match.lastgroup

            if kind == "word":
                start = match.start()

                # Daha uzun bir sözcüğün sonu renk işleci değildir.
                if start and data[start - 1] not in _BEFORE_WORD:
                    continue

                position = self._handle(match["word"], start, position)
            elif kind == "name":
                self._before_name = self._token_end
                self._last_name = match
            elif kind == "string":
                position = _string_end(data, match.start())

            self._token_end = position

        return self._events

    def _handle(self, word: bytes, start: int, end: int) -> int:
        """İşleci işler; aramanın süreceği yeri döner."""
        if word == b"q":
            self._stack.append(replace(self._state))
            self._events.append(_Mark.SAVE)
        elif word == b"Q":
            if self._stack:
                self._state = self._stack.pop()

            self._events.append(_Mark.RESTORE)
        elif word == b"BI":
            return _inline_image_end(self._data, start, self._is_ink)
        elif word.lower() in _DEVICE_OPERATORS:
            space = _DEVICE_OPERATORS[word.lower()]
            is_stroke = word.isupper()
            self._set_space(space, is_stroke)
            position, color = self._numbers(
                self._token_end, start, space.count
            )
            self._add(_SetColor(position, end, space, color, is_stroke))
        elif word in (b"cs", b"CS"):
            self._select_space(word, start, end)
        elif word in (b"sc", b"scn", b"SC", b"SCN"):
            self._select_color(word, start, end)
        else:
            self._handle_paint(word, start)

        return end

    def _handle_paint(self, word: bytes, start: int) -> None:
        if word == b"BT":
            self._add(_PaintNext(start))
        elif word == b"Do":
            self._add(_PaintNext(self._name_before(start).start()))
        elif word == b"cm":
            a, b, c, d = self._numbers(self._token_end, start, 6)[1][:4]
            self._state.scale *= abs(a * d - b * c) ** 0.5
        elif word not in _END_PATH:
            if self._path_start is None:
                count = 4 if word == b"re" else 2
                self._path_start = self._numbers(
                    self._token_end, start, count
                )[0]
        elif self._path_start is not None:
            if word in _FILL_PATH:
                self._add(
                    _PaintNext(self._path_start, start, self._state.scale)
                )

            self._path_start = None

    def _name_before(self, start: int) -> re.Match:
        """İşlecin hemen önündeki ad."""
        name = self._last_name

        if name is None or name.end() < self._token_end:
            raise UnsafeColorError("İşlecin adı yok.")

        return name

    def _select_space(self, word: bytes, start: int, end: int) -> None:
        is_stroke = word.isupper()
        match = self._name_before(start)
        name = match["name"]

        if name not in self._spaces:
            self._spaces[name] = _Space(self._find_space(decode_name(name[1:])))

        space = self._spaces[name]
        self._set_space(space, is_stroke)

        if not space.is_pattern:
            color = initial_color(space.value)
            self._add(
                _SetColor(match.start(), end, space, color, is_stroke)
            )
        elif space.base is None:
            self._add(_SetPattern(start, end, is_stroke))
        else:
            text = b"/%s %s" % (GRAY_PATTERN_NAME.encode(), word)
            self._add(_SetPattern(match.start(), end, is_stroke, text))

    def _select_color(self, word: bytes, start: int, end: int) -> None:
        is_stroke = word.isupper()
        space = self._state.stroke if is_stroke else self._state.fill

        if space is None:
            raise UnsafeColorError("Rengin uzayı bilinmiyor.")

        if not space.is_pattern:
            position, color = self._numbers(
                self._token_end, start, space.count
            )
            self._add(_SetColor(position, end, space, color, is_stroke))
            return

        if space.base is None:
            self._add(_SetPattern(start, end, is_stroke))
            return

        name = self._name_before(start)
        position, color = self._numbers(
            self._before_name, name.start(), space.base.count
        )
        self._add(
            _SetColor(
                position,
                end,
                space.base,
                color,
                is_stroke,
                suffix=self._data[name.start() : end],
            )
        )

    def _set_space(self, space: _Space, is_stroke: bool) -> None:
        if is_stroke:
            self._state.stroke = space
        else:
            self._state.fill = space

    def _numbers(
        self,
        low: int,
        end: int,
        count: int,
    ) -> tuple[int, Color]:
        """`end`den önceki `count` sayı ve başladıkları yer."""
        low = max(low, end - _MAX_OPERAND_BYTES)
        pieces = self._data[low:end].replace(b"\x00", b" ").rsplit(None, count)
        position = low + len(pieces[0]) if len(pieces) > count else low

        try:
            values = tuple(float(piece) for piece in pieces[-count:])
        except ValueError as error:
            raise UnsafeColorError("Renk değeri okunamadı.") from error

        if len(values) != count:
            raise UnsafeColorError("Renk değeri eksik.")

        return position, values

    def _add(self, event) -> None:
        self._events.append(event)


def _rewrite(
    data: bytes,
    events: list,
    tones: dict[_Space, dict[Color, float]],
    is_ink: bool,
) -> bytes:
    pieces = []
    copied = 0
    # Dolgunun gerçek tonu ve yazılan değeri; bilinmiyorsa None.
    raw = written = None
    stack = []

    for event in events:
        if event is _Mark.SAVE:
            stack.append((raw, written))
        elif event is _Mark.RESTORE:
            raw, written = stack.pop() if stack else (None, None)
        elif isinstance(event, _SetPattern):
            if event.text:
                pieces += (data[copied : event.start], event.text)
                copied = event.end

            if not event.is_stroke:
                raw = written = None
        elif isinstance(event, _SetColor):
            gray = tones[event.space][event.color]
            value = black_or_white(gray) if is_ink else gray

            if not event.is_stroke:
                is_pattern = event.suffix is not None
                raw, written = (None, None) if is_pattern else (gray, value)

            if event.suffix is not None:
                text = b" %s %s" % (_number(value), event.suffix)
            else:
                operator = b"G" if event.is_stroke else b"g"
                text = b" %s %s" % (_number(value), operator)

            pieces += (data[copied : event.start], text)
            copied = event.end
        elif raw is not None:
            value = black_or_white(raw)

            # Yolun biçimine yalnızca sonucu değiştirecekse bakılır.
            if value != black_or_white(raw, is_area=True) and (
                event.path_end is not None
                and not is_line_or_symbol(
                    data[event.position : event.path_end], event.scale
                )
            ):
                value = 1.0 - value

            if value != written:
                pieces += (
                    data[copied : event.position],
                    b" %s g " % _number(value),
                )
                copied = event.position
                written = value

    pieces.append(data[copied:])

    return b"".join(pieces)


def _number(value: float) -> bytes:
    text = f"{min(1.0, max(0.0, value)):.3f}".rstrip("0").rstrip(".")

    return text.encode()


def decode_name(name: bytes) -> str:
    """pikepdf'in sözlük anahtarlarında verdiği yazım; UTF-8 olmayan
    adlar da böyle bulunur."""
    return re.sub(
        rb"#([0-9A-Fa-f]{2})",
        lambda match: bytes([int(match[1], 16)]),
        name,
    ).decode("utf-8", "surrogateescape")


def _string_end(data: bytes, start: int) -> int:
    plain = _PLAIN_STRING.match(data, start)

    if plain is not None:
        return plain.end()

    depth = 0

    for match in _STRING_MARK.finditer(data, start):
        if match[0] == b"(":
            depth += 1
        elif match[0] == b")":
            depth -= 1

            if not depth:
                return match.end()

    raise UnsafeColorError("Metin kapanmıyor.")


def _inline_image_end(data: bytes, start: int, is_ink: bool) -> int:
    """Rengi değişmeyecek satır içi görselin bittiği yer."""
    begin = _INLINE_DATA.search(data, start)

    if begin is None:
        raise UnsafeColorError("Satır içi görsel okunamadı.")

    settings = data[start : begin.start()]
    is_plain_gray = _INLINE_GRAY.search(settings) is not None and (
        not is_ink or _INLINE_ONE_BIT.search(settings) is not None
    )

    if _INLINE_MASK.search(settings) is None and not is_plain_gray:
        raise InlineImageError

    for end in _INLINE_END.finditer(data, begin.end() - 1):
        after = data[end.end() : end.end() + _AFTER_INLINE_BYTES]

        if _AFTER_INLINE.match(after):
            return end.end()

    raise UnsafeColorError("Satır içi görsel kapanmıyor.")
