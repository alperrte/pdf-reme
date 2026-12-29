"""İçerik akışının, her işlecin bayt aralığı bilinerek okunması ve yalnızca
seçilen aralıkların değiştirilmesi."""

from collections.abc import Iterable
from dataclasses import dataclass

import pikepdf
from pikepdf import Array, ObjectType, Operator, Stream

INLINE_IMAGE = "BI"
# V1'deki `page_content.py` sınırlarıyla aynı.
MAX_CONTENT_BYTES = 32 * 1024 * 1024
MAX_INSTRUCTIONS = 2_000_000
_SEPARATOR = b"\n"


class ContentLimitError(ValueError):
    pass


class DamagedContentError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Patch:
    start: int
    end: int
    data: bytes


@dataclass(frozen=True, slots=True, eq=False)
class Instruction:
    """`spans`: işlenenlerin bayt aralıkları; `start`-`end` hepsini ve
    işleci kapsar."""

    index: int
    operator: str
    operands: tuple
    spans: tuple[tuple[int, int], ...]
    start: int
    end: int

    def replaced_by(self, data: bytes) -> Patch:
        # `Td[(a)]TJ` gibi içerikte önceki işlece yapışmasın.
        return Patch(self.start, self.end, b" " + data if data else b"")


@dataclass(frozen=True)
class ContentSource:
    """Bir sayfanın veya formun açılmış içeriği. Sayfanın içeriği birkaç
    akışa bölünmüş olabilir; `parts` her akışın birleşik metindeki yeridir."""

    data: bytes
    parts: tuple[tuple[int, int], ...]

    @classmethod
    def of(cls, container) -> "ContentSource":
        chunks, parts, position = [], [], 0

        for stream in content_streams(container):
            chunk = stream.read_bytes()

            if position + len(chunk) > MAX_CONTENT_BYTES:
                raise ContentLimitError("İçerik çok büyük.")

            chunks.append(chunk)
            parts.append((position, position + len(chunk)))
            position += len(chunk) + len(_SEPARATOR)

        return cls(_SEPARATOR.join(chunks), tuple(parts))

    def stream_position(self, offset: int) -> tuple[int, int]:
        """(akış sırası, akış içindeki bayt)."""
        for index, (start, end) in enumerate(self.parts):
            if start <= offset <= end:
                return index, offset - start

        raise ValueError("Konum içeriğin dışında.")

    def instructions(self) -> list[Instruction]:
        # Belgeye geçici nesne eklenmesin diye ayrı bir belgede okunur.
        with pikepdf.new() as scratch:
            page = scratch.add_blank_page()
            page.obj.Contents = scratch.make_stream(self.data)
            reader = _Reader()
            page.parse_contents(reader)

            # qpdf bozuk içeriği hata vermeden kırpar; tek iz uyarılardır.
            if scratch.get_warnings() or reader.has_leftovers:
                raise DamagedContentError("İçerik akışı bozuk.")

        return reader.instructions

    def patched(self, patches: Iterable[Patch]) -> bytes:
        return apply_patches(self.data, patches)

    def patched_parts(self, patches: Iterable[Patch]) -> list[bytes | None]:
        """Akış başına yeni içerik; değişmeyen akış için None."""
        by_part: dict[int, list[Patch]] = {}

        for patch in patches:
            index, start = self.stream_position(patch.start)
            offset = self.parts[index][0]

            if patch.end > self.parts[index][1]:
                raise DamagedContentError("İşlem iki akışa bölünmüş.")

            by_part.setdefault(index, []).append(
                Patch(start, patch.end - offset, patch.data)
            )

        return [
            apply_patches(self.data[start:end], by_part[index])
            if index in by_part
            else None
            for index, (start, end) in enumerate(self.parts)
        ]


def content_streams(container) -> list[Stream]:
    if isinstance(container, pikepdf.Page):
        container = container.obj.get("/Contents")

    if isinstance(container, Stream):
        return [container]

    if isinstance(container, Array):
        return [item for item in container if isinstance(item, Stream)]

    return []


def apply_patches(data: bytes, patches: Iterable[Patch]) -> bytes:
    result, position = [], 0

    for patch in sorted(patches, key=lambda item: item.start):
        if patch.start < position:
            raise ValueError("Değişiklikler çakışıyor.")

        result += [data[position : patch.start], patch.data]
        position = patch.end

    return b"".join([*result, data[position:]])


def _detached(item):
    """Okuma bitince kapanan geçici belgeye bağlı olmayan kopya; bağlı nesneyi
    sonradan kullanmak serbest bırakılmış belleğe erişir."""
    if not isinstance(item, pikepdf.Object):
        return item

    data = item.unparse()

    if item._type_code == ObjectType.inlineimage:
        # Görselin ham baytları; PDF söz dizimi değildir.
        return data

    return pikepdf.Object.parse(data)


class _Reader(pikepdf.StreamParser):
    def __init__(self) -> None:
        super().__init__()
        self.instructions: list[Instruction] = []
        self._operands: list = []
        self._spans: list[tuple[int, int]] = []
        self._inline_start: int | None = None

    @property
    def has_leftovers(self) -> bool:
        return bool(self._operands) or self._inline_start is not None

    def handle_object(self, item, offset: int, length: int) -> None:
        if not isinstance(item, Operator):
            self._operands.append(_detached(item))
            self._spans.append((offset, offset + length))
            return

        name = str(item)

        if name == "BI":
            self._inline_start = offset
            return

        if name in ("ID", "EI") and self._inline_start is None:
            # Görselin baytları işlem sanılarak okunmuş olabilir.
            raise DamagedContentError("Satır içi görselin sınırı belirsiz.")

        if name == "ID":
            return

        start = self._spans[0][0] if self._spans else offset

        if name == "EI":
            name, start = INLINE_IMAGE, self._inline_start
            self._inline_start = None

        if len(self.instructions) >= MAX_INSTRUCTIONS:
            raise ContentLimitError("İçerik çok kalabalık.")

        self.instructions.append(
            Instruction(
                len(self.instructions),
                name,
                tuple(self._operands),
                tuple(self._spans),
                start,
                offset + length,
            )
        )
        self._operands, self._spans = [], []

    def handle_eof(self) -> None:
        pass
