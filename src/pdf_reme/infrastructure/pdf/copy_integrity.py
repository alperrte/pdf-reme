"""Kopyanın kaynakla aynı içeriği taşıdığını kanıtlar."""

from collections.abc import Iterator

import pikepdf
from pikepdf import Array, Dictionary, Name, Stream

# qpdf /Extensions girdisini, akış boyunu ve boş girdileri kendisi günceller.
_ROOT_KEYS = frozenset({"/Extensions"})
_STREAM_KEYS = frozenset({"/Length"})
_FILTER_KEYS = frozenset({"/Filter", "/DecodeParms"})
_CONTAINERS = (Stream, Dictionary, Array)

_Pair = tuple[object, object]


class IncompleteCopyError(RuntimeError):
    """Kopya kaynağın içeriğini eksiksiz taşımıyor."""


def ensure_complete_copy(source: pikepdf.Pdf, copy: pikepdf.Pdf) -> None:
    """Sayfaların sırası ve içeriği, kaynaklar, formlar, notlar ve belgenin
    öteki yapıları birebir aynı değilse IncompleteCopyError yükseltir."""
    if len(source.pages) != len(copy.pages):
        raise IncompleteCopyError("Kopyanın sayfa sayısı farklı.")

    # Her nesnenin kopyada tek karşılığı vardır; bağlantılar da böyle
    # denetlenir. Özyinelemesiz: bozuk belgede iç içelik sınırsız olabilir.
    counterparts: dict[tuple[int, int], object] = {}
    pending = [
        *_entry_pairs(source.Root, copy.Root, _ROOT_KEYS),
        *_entry_pairs(source.docinfo, copy.docinfo),
    ]

    while pending:
        value, other = pending.pop()

        if isinstance(value, pikepdf.Object) and value.is_indirect:
            identity = _identity(other)

            if value.objgen in counterparts:
                if counterparts[value.objgen] != identity:
                    raise IncompleteCopyError("Bağlantı farklı.")

                continue

            counterparts[value.objgen] = identity

        pending.extend(_compared(value, other))


def _identity(value: object) -> tuple[int, int] | None:
    return value.objgen if isinstance(value, pikepdf.Object) else None


def _compared(value: object, other: object) -> Iterator[_Pair]:
    """İki değeri karşılaştırır; bakılacak alt değerleri verir."""
    if _kind(value) is not _kind(other):
        raise IncompleteCopyError("Değer türü farklı.")

    if isinstance(value, Stream):
        data = value.read_raw_bytes()

        if data and data == other.read_raw_bytes():
            return _entry_pairs(value, other, _STREAM_KEYS)

        # qpdf boş akışı ve şifresiz kopyadaki üst veriyi sıkıştırmadan yazar.
        if (
            data and value.get("/Type") != Name.Metadata
        ) or value.read_bytes() != other.read_bytes():
            raise IncompleteCopyError("Veri akışı farklı.")

        return _entry_pairs(value, other, _STREAM_KEYS | _FILTER_KEYS)

    if isinstance(value, Dictionary):
        return _entry_pairs(value, other)

    if isinstance(value, Array):
        if len(value) != len(other):
            raise IncompleteCopyError("Dizi farklı.")

        return zip(value, other)

    if value != other:
        raise IncompleteCopyError("Değer farklı.")

    return iter(())


def _kind(value: object) -> type | None:
    return next(
        (kind for kind in _CONTAINERS if isinstance(value, kind)), None
    )


def _entry_pairs(
    value: Dictionary, other: Dictionary, ignored: frozenset[str] = frozenset()
) -> Iterator[_Pair]:
    keys = set(value.keys()) - ignored

    if keys != set(other.keys()) - ignored:
        raise IncompleteCopyError("Sözlük girdileri farklı.")

    # UTF-8 olmayan adlarda get() hata verir.
    return ((value[key], other[key]) for key in keys)
