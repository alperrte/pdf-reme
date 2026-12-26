"""Hızlı ön inceleme için belgeyi temsil eden birkaç sayfa."""

from collections.abc import Iterable
from pathlib import Path

import pikepdf
from pikepdf import Array, Dictionary, Name, Stream

from pdf_reme.application.compression.cancellation import CancellationToken

MAX_SAMPLE_PAGES = 6
# Örnek belgenin bundan büyük bir payıysa tamamını incelemek daha iyidir.
MAX_SAMPLE_SHARE = 0.5


def write_page_sample(
    pdf: pikepdf.Pdf,
    target: Path,
    token: CancellationToken,
) -> float | None:
    """Örnek sayfaları target'a yazar ve bütün sayfaların bayt toplamının
    örneklenenlerinkine oranını döner. Örnek belgeye göre büyük kalıyorsa
    yazmadan None döner."""
    seen: set[tuple[int, int]] = set()
    sizes = []

    for page in pdf.pages:
        token.raise_if_cancelled()
        sizes.append(_new_stream_bytes(page, seen))

    total = sum(sizes)
    pages = [pdf.pages[index] for index in _spread_pages(sizes, total)]
    seen = set()
    sampled = sum(_new_stream_bytes(page, seen) for page in pages)

    if sampled <= 0 or sampled > total * MAX_SAMPLE_SHARE:
        return None

    with pikepdf.new() as sample:
        for page in pages:
            token.raise_if_cancelled()
            sample.pages.append(page)

            # Yer imi ve form bağları başka sayfaların içeriğini taşımasın.
            if "/Annots" in sample.pages[-1].obj:
                del sample.pages[-1].obj.Annots

        sample.save(target, compress_streams=False)

    return total / sampled


def _spread_pages(sizes: list[int], total: int) -> list[int]:
    """Bayt toplamını eşit dilimlere bölen sayfalar: büyük sayfaların
    seçilme olasılığı, belgedeki payları kadardır."""
    marks = [
        total * (index + 0.5) / MAX_SAMPLE_PAGES
        for index in range(MAX_SAMPLE_PAGES)
    ]
    chosen = []
    passed = 0

    for index, size in enumerate(sizes):
        passed += size

        if marks and passed > marks[0]:
            chosen.append(index)
            marks = [mark for mark in marks if mark >= passed]

    return chosen


def _new_stream_bytes(
    page: pikepdf.Page,
    seen: set[tuple[int, int]],
) -> int:
    """Sayfanın, `seen` içinde olmayan içerik ve XObject akışlarının
    boyutu. Bulunanlar `seen`e eklenir."""
    contents = page.obj.get("/Contents")
    pending = list(contents) if isinstance(contents, Array) else [contents]
    pending.extend(_x_objects(page.obj.get("/Resources"), seen))
    size = 0

    while pending:
        stream = pending.pop()

        if not isinstance(stream, Stream) or stream.objgen in seen:
            continue

        seen.add(stream.objgen)
        length = stream.get("/Length")
        size += max(0, length) if isinstance(length, int) else 0

        if stream.get("/Subtype") == Name.Form:
            pending.extend(_x_objects(stream.get("/Resources"), seen))
        elif isinstance(stream.get("/SMask"), Stream):
            pending.append(stream.SMask)

    return size


def _x_objects(
    resources: pikepdf.Object | None,
    seen: set[tuple[int, int]],
) -> Iterable[pikepdf.Object]:
    """Sayfaların paylaştığı sözlük yeniden taranmaz."""
    if not isinstance(resources, Dictionary):
        return []

    x_objects = resources.get("/XObject")

    if not isinstance(x_objects, Dictionary):
        return []

    if x_objects.is_indirect:
        if x_objects.objgen in seen:
            return []

        seen.add(x_objects.objgen)

    return [x_objects[key] for key in x_objects]
