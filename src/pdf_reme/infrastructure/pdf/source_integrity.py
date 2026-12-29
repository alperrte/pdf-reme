"""Kaynağın eksiksiz okunabildiğini kanıtlar. qpdf okuyamadığı nesneyi
sessizce boş sayar; belge bu yüzden pypdf ile de okunup karşılaştırılır."""

import re
from collections.abc import Iterator

import pikepdf
from pikepdf import Array, Dictionary, Stream
from pypdf import PdfReader
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    IndirectObject,
    NameObject,
    NullObject,
    PdfObject,
    StreamObject,
)

from pdf_reme.application.compression.errors import (
    CompressionErrorReason,
    SourceRejectedError,
)
from pdf_reme.infrastructure.pdf.pdf_decode_limits import (
    MAX_CONTENT_BYTES,
    decoded_size,
)
from pdf_reme.infrastructure.pdf.pdf_source import source_rejected

_LINE_ENDS = b"\r\n"
_INHERITED_PAGE_KEYS = ("/Resources", "/MediaBox", "/CropBox", "/Rotate")
_NAME_ESCAPE = re.compile(rb"#([0-9A-Fa-f]{2})")
# İçerikteki adlar ve işleçler.
_CONTENT_TOKEN = re.compile(rb"/[^\0\t\n\f\r ()<>\[\]{}/%]*|[A-Za-z]+")
_EMPTY_OBJECT = re.compile(r"\(object (\d+) .*empty object treated as null")
# Kaynak grubunu kullanan sayfa işleçleri; /ProcSet hiç kullanılmaz.
_GROUP_OPERATORS = {
    "/Font": (b"Tf",),
    "/XObject": (b"Do",),
    "/ExtGState": (b"gs",),
    "/ColorSpace": (b"cs", b"CS", b"BI"),
    "/Pattern": (b"scn", b"SCN"),
    "/Shading": (b"sh",),
    "/Properties": (b"BDC", b"DP"),
}

_Pair = tuple[PdfObject | None, object]


def ensure_readable_source(reader: PdfReader, pdf: pikepdf.Pdf) -> None:
    _ensure_readers_agree(reader, pdf)
    content = _PageContent(_empty_objects(pdf))

    for page, other in zip(reader.pages, pdf.pages):
        content.ensure_present(page, other.obj)


def _ensure_readers_agree(reader: PdfReader, pdf: pikepdf.Pdf) -> None:
    """pypdf'in gördüğü her nesneyi qpdf de görmelidir. Adlar, metinler ve
    sayılar karşılaştırılmaz: pypdf onları yorumlayarak okur."""
    visited: set[int] = set()
    pending: list[_Pair] = [
        (reader.root_object, pdf.Root),
        *(
            (_entry(page, key), _inherited(other.obj, key))
            for page, other in zip(reader.pages, pdf.pages)
            for key in _INHERITED_PAGE_KEYS
        ),
    ]

    while pending:
        value, other = pending.pop()
        listed = True

        if isinstance(value, IndirectObject):
            if value.idnum in visited:
                continue

            visited.add(value.idnum)
            listed = _is_listed(reader, value)
            value = value.get_object()

        if value is None or isinstance(value, NullObject):
            continue

        if other is None:
            # Uyarı yoksa ve nesne tablosunda yazıyorsa bilerek silinmiştir.
            if not listed or pdf.get_warnings():
                raise _corrupt()

            continue

        pending.extend(_children(value, other))


def _is_listed(reader: PdfReader, value: IndirectObject) -> bool:
    """Nesne tablosunda olmayan nesneyi pypdf dosyada arayıp bulur ve tabloya
    ekler; qpdf ise uyarmadan boş sayar."""
    tables = (
        reader.xref_objStm,
        reader.xref.get(value.generation, ()),
        *reader.xref_free_entry.values(),
    )

    return any(value.idnum in table for table in tables)


def _empty_objects(pdf: pikepdf.Pdf) -> set[int]:
    """Gövdesi boş veya sıfırlarla dolu nesneler; bütün belge okunduktan
    sonra bilinir."""
    matches = (
        _EMPTY_OBJECT.search(str(warning)) for warning in pdf.get_warnings()
    )

    return {int(match[1]) for match in matches if match}


def _children(value: PdfObject, other: object) -> Iterator[_Pair]:
    if isinstance(value, StreamObject) and not (
        isinstance(other, Stream) and _same_data(value, other)
    ):
        raise _corrupt()

    if isinstance(value, DictionaryObject):
        if not isinstance(other, (Dictionary, Stream)):
            raise _corrupt()

        names = _names(other)
        # qpdf sayfa ağacındaki ortak değerleri sayfalara taşır.
        is_page_tree = "/Kids" in value and "/Count" in value

        return (
            (child, other[names[key]] if key in names else None)
            for key, child in value.items()
            if not (is_page_tree and key in _INHERITED_PAGE_KEYS)
        )

    if isinstance(value, ArrayObject):
        if not isinstance(other, Array) or len(value) != len(other):
            raise _corrupt()

        return zip(value, other)

    return iter(())


def _same_data(value: StreamObject, other: Stream) -> bool:
    """pypdf şifrelenmemiş üst veriyi de çözmeye çalışır; sondaki satır
    sonunu iki okuyucu farklı sayabilir."""
    return value.get("/Type") == "/Metadata" or value._data.rstrip(
        _LINE_ENDS
    ) == other.read_raw_bytes().rstrip(_LINE_ENDS)


def _names(value: Dictionary | Stream) -> dict[str, str]:
    """pypdf'in okuduğu biçimden belgedeki ada."""
    names = value.keys()

    return {_pypdf_name(name): name for name in names}


def _pypdf_name(name: str) -> str:
    raw = name.encode("utf-8", "surrogateescape")

    for charset in NameObject.CHARSETS:
        try:
            return raw.decode(charset)
        except UnicodeDecodeError:
            continue

    return name


class _PageContent:
    def __init__(self, empty_objects: set[int]) -> None:
        self._empty_objects = empty_objects

    def ensure_present(
        self, page: DictionaryObject, other: Dictionary
    ) -> None:
        """Boş sayfada içerik hiç yoktur. İçeriği olduğunu söyleyen ama
        içeriği bulunamayan sayfa hasarlıdır; kopyada sessizce boş kalırdı."""
        contents, streams = _entry(page, "/Contents"), other.get("/Contents")

        if self._is_lost(contents, streams):
            raise _corrupt()

        if isinstance(_resolved(contents), ArrayObject):
            parts = list(zip(_resolved(contents), streams))
        else:
            parts = [(contents, streams)]

        if any(
            self._is_lost(part, stream)
            or not isinstance(
                _resolved(part), (StreamObject, NullObject, type(None))
            )
            for part, stream in parts
        ):
            raise _corrupt()

        content = [stream for _, stream in parts if stream is not None]
        # Form nesneleri kendi içeriğini ve kaynaklarını taşır.
        owners = [(page, _inherited(other, "/Resources"), content)]
        visited: set[int] = set()

        while owners:
            owner, resources, content = owners.pop()
            self._ensure_used_resources(owner, resources, content)

            for value, form in _forms(owner, resources):
                if value.idnum not in visited:
                    visited.add(value.idnum)
                    owners.append(
                        (value.get_object(), form.get("/Resources"), [form])
                    )

    def _ensure_used_resources(
        self,
        owner: DictionaryObject,
        resources: object,
        content: list[Stream],
    ) -> None:
        value = _entry(owner, "/Resources")

        if self._is_lost(value, resources):
            raise _corrupt()

        lost: set[bytes] = set()

        for name, group, items in _named_pairs(value, resources):
            if self._is_lost(group, items):
                lost.update(_GROUP_OPERATORS.get(name, ()))

            for key, entry, item in _named_pairs(group, items):
                if self._is_lost(entry, item):
                    # Başka yazılmış ad içerikte güvenle aranamaz.
                    if not key.isascii():
                        raise _corrupt()

                    lost.add(key.encode())

        if lost and _uses(content, lost):
            raise _corrupt()

    def _is_lost(self, value: PdfObject | None, other: object) -> bool:
        """Başvurulan nesne belgede yok mu? Açıkça null yazan nesne boş
        girdidir, kayıp değildir."""
        if not isinstance(value, IndirectObject):
            return False

        resolved = value.get_object()
        known = value.pdf.cache_get_indirect_object(
            value.generation, value.idnum
        )

        if isinstance(known, NullObject):
            return value.idnum in self._empty_objects

        return other is None or isinstance(resolved, (NullObject, type(None)))


def _forms(
    owner: DictionaryObject, resources: object
) -> Iterator[tuple[IndirectObject, Stream]]:
    for name, group, items in _named_pairs(
        _entry(owner, "/Resources"), resources
    ):
        if name != "/XObject":
            continue

        for _, value, item in _named_pairs(group, items):
            if (
                isinstance(value, IndirectObject)
                and isinstance(item, Stream)
                and item.get("/Subtype") == pikepdf.Name.Form
            ):
                yield value, item


def _inherited(node: object, key: str) -> object:
    seen = set()

    while isinstance(node, Dictionary) and node.objgen not in seen:
        if key in node:
            return node[key]

        seen.add(node.objgen)
        node = node.get("/Parent")

    return None


def _named_pairs(value, other) -> Iterator[tuple[str, PdfObject, object]]:
    value = _resolved(value)

    if not isinstance(value, DictionaryObject) or not isinstance(
        other, Dictionary
    ):
        return

    names = _names(other)

    for key, child in value.items():
        yield key, child, other[names[key]] if key in names else None


def _entry(value: DictionaryObject, key: str) -> PdfObject | None:
    return value.raw_get(key) if key in value else None


def _resolved(value: PdfObject | None) -> PdfObject | None:
    return None if value is None else value.get_object()


def _uses(streams: list[Stream], tokens: set[bytes]) -> bool:
    """İçerikte adı geçmeyen kaynak kullanılmıyordur. Güvenle açılamayan
    içerikte kullanıldığı varsayılır."""
    for stream in streams:
        if decoded_size(stream, MAX_CONTENT_BYTES) > MAX_CONTENT_BYTES:
            return True

        try:
            content = stream.read_bytes()
        except pikepdf.PdfError:
            return True

        if any(
            _NAME_ESCAPE.sub(_unescaped, token[0]) in tokens
            for token in _CONTENT_TOKEN.finditer(content)
        ):
            return True

    return False


def _unescaped(escape: re.Match[bytes]) -> bytes:
    return bytes.fromhex(escape[1].decode())


def _corrupt() -> SourceRejectedError:
    return source_rejected(CompressionErrorReason.SOURCE_CORRUPT)
