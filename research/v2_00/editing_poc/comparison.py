"""İki belgedeki PDF nesnelerinin içerikçe karşılaştırılması."""

from collections.abc import Iterable

import pikepdf
from pikepdf import Array, Dictionary, Stream

# Kayıtta sıkıştırma eklenebilir; veri ayrıca karşılaştırılır.
_ENCODING_KEYS = frozenset({"/Length", "/Filter", "/DecodeParms"})
# qpdf bu anahtarı kayıtta kendisi günceller.
_REWRITTEN_ROOT_KEYS = frozenset({"/Extensions"})
_PAGE_CONTENT_KEYS = frozenset({"/Contents", "/Resources"})
_MAPPINGS = (Dictionary, dict)
Pair = tuple[object, object]


def same_outside(old: pikepdf.Pdf, new: pikepdf.Pdf, edited_page: int) -> bool:
    """Düzenlenen sayfanın içeriği ve kaynakları dışında belgedeki her
    nesne aynı mı? O ikisi ayrıca denetlenir."""
    if len(old.pages) != len(new.pages):
        return False

    page, changed = old.pages[edited_page].obj, new.pages[edited_page].obj
    roots = _without(old.Root, _REWRITTEN_ROOT_KEYS), _without(
        new.Root, _REWRITTEN_ROOT_KEYS
    )

    return same_objects(
        [
            roots,
            (old.trailer.get("/Info"), new.trailer.get("/Info")),
            (
                _without(page, _PAGE_CONTENT_KEYS),
                _without(changed, _PAGE_CONTENT_KEYS),
            ),
        ],
        {(page.objgen, changed.objgen)},
    )


def same_objects(
    pairs: Iterable[Pair], checked: Iterable[Pair] = ()
) -> bool:
    """pikepdf'in `==` işlemi ortak alt nesneleri her yoldan yeniden gezer;
    bozuk belgede bitmez. Burada her dolaylı nesne çifti bir kez gezilir.

    `checked`: gezilmeyecek çiftlerin nesne numaraları."""
    waiting, seen = list(pairs), set(checked)

    while waiting:
        old, new = waiting.pop()
        # Sıra numarası yalnızca dolaylı nesnelerde vardır.
        pair = getattr(old, "objgen", (0, 0)), getattr(new, "objgen", (0, 0))

        if pair in seen:
            continue

        if (0, 0) not in pair:
            seen.add(pair)

        if isinstance(old, Stream) and isinstance(new, Stream):
            if not _same_data(old, new, waiting):
                return False

            old, new = stream_settings(old), stream_settings(new)

        if isinstance(old, _MAPPINGS) and isinstance(new, _MAPPINGS):
            if set(old.keys()) != set(new.keys()):
                return False

            waiting += ((value, new[key]) for key, value in old.items())
        elif isinstance(old, Array) and isinstance(new, Array):
            if len(old) != len(new):
                return False

            waiting += zip(old, new)
        elif old != new:
            return False

    return True


def stream_settings(stream: Stream) -> dict[str, object]:
    return _without(stream.stream_dict, _ENCODING_KEYS)


def _without(item: Dictionary, keys: frozenset[str]) -> dict[str, object]:
    return {key: value for key, value in item.items() if key not in keys}


def _same_data(old: Stream, new: Stream, waiting: list[Pair]) -> bool:
    if old.get("/Filter") != new.get("/Filter"):
        # qpdf sıkıştırılmamış akışı kaydederken sıkıştırır.
        return old.read_bytes() == new.read_bytes()

    waiting.append((old.get("/DecodeParms"), new.get("/DecodeParms")))

    return old.read_raw_bytes() == new.read_raw_bytes()
