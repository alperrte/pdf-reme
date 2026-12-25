"""Hangi belgenin hangi sayfasına hangi numaranın yazılacağı."""

from collections.abc import Sequence
from dataclasses import dataclass

from pdf_reme.application.bates.options import BatesOptions


@dataclass(frozen=True)
class DocumentNumbers:
    page_count: int
    # Sayfa numarası → yazılacak sayı; numaralanmayan sayfa yoktur.
    values: dict[int, int]

    @property
    def first(self) -> int | None:
        return next(iter(self.values.values()), None)

    @property
    def last(self) -> int | None:
        return next(reversed(self.values.values()), None)


def plan_numbers(
    page_counts: Sequence[int],
    options: BatesOptions,
) -> tuple[DocumentNumbers, ...]:
    """Belgeler verilen sırayla numaralanır. Önizleme, liste ve çıktı
    aynı planı kullanır."""
    documents = []
    number = options.start

    for page_count in page_counts:
        if options.restart_per_document:
            number = options.start

        values = {}

        for page in range(1, page_count + 1):
            included = options.includes(page)

            if included:
                values[page] = number

            if included or options.count_skipped_pages:
                number += options.step

        documents.append(DocumentNumbers(page_count, values))

    return tuple(documents)
