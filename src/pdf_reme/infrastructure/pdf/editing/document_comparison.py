"""İki belgenin nesne ağlarının birebir karşılaştırılması.

pikepdf'in `==` işleci kullanılmaz: ortak alt nesneleri her yoldan yeniden
gezer. Burada her nesne bir kez gezilir ve nesne numaraları bire bir
eşleşir: kaynaktaki iki ayrı nesnenin yerine tek nesne (veya tersi) konursa,
içerikleri aynı olsa da fark sayılır. Yoksa bağlantı benzer içerikli başka
sayfaya, katman listesi benzer adlı başka katmana çevrilebilirdi."""

import re
import zlib
from collections.abc import Callable, Collection
from decimal import Decimal

from pikepdf import Array, Dictionary, Name, Object, Stream

from pdf_reme.infrastructure.pdf.content.budget import ContentLimitError
from pdf_reme.infrastructure.pdf.content.stream_decoder import decode_stream
from pdf_reme.infrastructure.pdf.pdf_decode_limits import MAX_STREAM_BYTES

# İki iptal denetimi arasında karşılaştırılan nesne.
_NODES_PER_CHECK = 1000
# Kayıtta sıkıştırma eklenebilir; açık veri ayrıca karşılaştırılır. /DL açık
# boy için ipucudur.
_ENCODING_KEYS = frozenset({"/Length", "/Filter", "/DecodeParms", "/DL"})
_XOBJECT = "/XObject"
_REFERENCE = re.compile(rb"\d+ \d+ R")

_Pairs = list[tuple[object, object]]
_Id = tuple[int, int]


class GraphComparison:
    """Eşleşmeler çağrılar arasında saklanır; bu yüzden tek bir belge çifti
    için kullanılır."""

    def __init__(self, check_cancelled: Callable[[], None]) -> None:
        self._check_cancelled = check_cancelled
        self._forward: dict[_Id, _Id] = {}
        self._backward: dict[_Id, _Id] = {}
        self._compared = 0

    def pair(self, old: Object, new: Object) -> bool:
        """İki dolaylı nesneyi, içlerine bakmadan birbirinin karşılığı yapar.
        Biri zaten başkasıyla eşleşmişse False."""
        old_id, new_id = old.objgen, new.objgen
        known = self._forward.get(old_id)

        if known is not None:
            return known == new_id

        if new_id in self._backward:
            return False

        self._forward[old_id] = new_id
        self._backward[new_id] = old_id

        return True

    def same(self, old: object, new: object) -> bool:
        return self._drain([(old, new)])

    def same_entries(
        self, old: Object, new: Object, ignored: frozenset[str] = frozenset()
    ) -> bool:
        """Sözlüklerin `ignored` dışındaki girdileri aynı mı?"""
        pending: _Pairs = []

        return _queue_entries(old, new, ignored, pending) and self._drain(
            pending
        )

    def keeps_resources(
        self,
        old: object,
        new: object,
        unused: Collection[str] = frozenset(),
    ) -> bool:
        """Eski adların hepsi aynı kaynağı gösteriyor; yeni ad eklenebilir,
        `unused` içindeki görsel ve form adları ise silinmiş olabilir.
        Sözlüklerin kendisi kopyalanmış olabilir, girdileri olamaz."""
        if not isinstance(old, Dictionary):
            return self.same(old, new)

        if not isinstance(new, Dictionary):
            return False

        for category, items in _entries(old).items():
            kept = new.get(category)
            lost = unused if category == _XOBJECT else ()

            if not isinstance(items, Dictionary):
                if not self.same(items, kept):
                    return False
            elif not isinstance(kept, Dictionary) or not all(
                self.same(item, kept.get(name))
                for name, item in _entries(items).items()
                if name not in lost or name in kept
            ):
                return False

        return True

    def _drain(self, pending: _Pairs) -> bool:
        while pending:
            self._compared += 1

            if self._compared % _NODES_PER_CHECK == 0:
                self._check_cancelled()

            if not self._same_node(*pending.pop(), pending):
                return False

        return True

    def _same_node(self, old: object, new: object, pending: _Pairs) -> bool:
        """Nesnenin kendisini karşılaştırır, çocuklarını sıraya koyar."""
        # Sayı, mantıksal değer ve null Python değeri olarak gelir.
        if not isinstance(old, Object) or not isinstance(new, Object):
            return _same_scalar(old, new)

        kind = _kind(old)

        if kind is not _kind(new):
            return False

        if kind is Object:
            return old.unparse(resolved=True) == new.unparse(resolved=True)

        if old.is_indirect != new.is_indirect:
            return False

        if old.is_indirect:
            known = self._forward.get(old.objgen)

            if known is not None:
                return known == new.objgen

            if not self.pair(old, new):
                return False

        if kind is Stream:
            return _same_data(old, new, pending) and _queue_entries(
                old, new, _ENCODING_KEYS, pending
            )

        if _is_identical_text(old, new):
            return True

        if kind is Dictionary:
            return _queue_entries(old, new, frozenset(), pending)

        if len(old) != len(new):
            return False

        pending.extend(zip(old, new, strict=True))

        return True


def _same_scalar(old: object, new: object) -> bool:
    """Bellekte ondalık kurulan -12, dosyadan tam sayı olarak okunur; sayılar
    değerleriyle karşılaştırılır. true ise 1 değildir."""
    if _is_number(old) and _is_number(new):
        return old == new

    return type(old) is type(new) and old == new


def _is_number(value: object) -> bool:
    return isinstance(value, (int, Decimal)) and not isinstance(value, bool)


def _kind(value: Object) -> type:
    for kind in (Stream, Dictionary, Array):
        if isinstance(value, kind):
            return kind

    return Object


def _entries(value: Object) -> dict[str, object]:
    """null değerli girdi yok sayılır; qpdf onu kaydederken siler."""
    return {key: item for key, item in value.items() if item is not None}


def _queue_entries(
    old: Object, new: Object, ignored: frozenset[str], pending: _Pairs
) -> bool:
    before, after = _entries(old), _entries(new)
    keys = before.keys() - ignored

    if keys != after.keys() - ignored:
        return False

    pending.extend((before[key], after[key]) for key in keys)

    return True


def _is_identical_text(old: Object, new: Object) -> bool:
    """Başka nesneye başvurmayan dizi ve sözlük (kutu, genişlik listesi) tek
    adımda karşılaştırılır. False yalnızca "tek tek bak" demektir."""
    text = old.unparse(resolved=True)

    return text == new.unparse(resolved=True) and not _REFERENCE.search(text)


def _same_data(old: Object, new: Object, pending: _Pairs) -> bool:
    old_raw, new_raw = old.read_raw_bytes(), new.read_raw_bytes()
    old_filter, new_filter = old.get("/Filter"), new.get("/Filter")

    if old_raw == new_raw and _serialized(old_filter) == _serialized(new_filter):
        # JBIG2 parametreleri başka akışa başvurabilir.
        pending.append((old.get("/DecodeParms"), new.get("/DecodeParms")))
        return True

    # qpdf boş akışa süzgeç adı yazıp veri yazmayabilir.
    if not old_raw and not new_raw:
        return True

    # qpdf süzgeçsiz akışı kaydederken sıkıştırır; en sık durum ucuza biter.
    if old_filter is None and _is_plain_flate(new):
        return _inflates_to(new_raw, old_raw)

    if new_filter is None and _is_plain_flate(old):
        return _inflates_to(old_raw, new_raw)

    try:
        first = decode_stream(old, MAX_STREAM_BYTES)
        second = decode_stream(new, MAX_STREAM_BYTES)
    except ContentLimitError:
        return False

    return (
        not first.is_damaged
        and not second.is_damaged
        and first.data == second.data
    )


def _serialized(value: object) -> object:
    return value.unparse(resolved=True) if isinstance(value, Object) else value


def _is_plain_flate(stream: Object) -> bool:
    return (
        stream.get("/Filter") == Name.FlateDecode
        and stream.get("/DecodeParms") is None
    )


def _inflates_to(compressed: bytes, plain: bytes) -> bool:
    """En çok `plain` boyundan bir bayt fazlası açılır."""
    inflater = zlib.decompressobj()

    try:
        data = inflater.decompress(compressed, len(plain) + 1)
    except zlib.error:
        return False

    return inflater.eof and data == plain
