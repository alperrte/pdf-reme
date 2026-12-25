from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path

from pikepdf import Pdf

from pdf_reme.infrastructure.pdf.page_assembler import (
    SourcePage,
    write_pages,
)
from pdf_reme.infrastructure.pdf.pdf_sources import (
    open_unencrypted,
    require_different_file,
    require_page,
    require_pdf_file,
)
from pdf_reme.infrastructure.pdf.staged_output import all_or_nothing

_MIN_PARTS = 2
_SAME_FILE = "Çıktı dosyası kaynak PDF ile aynı olamaz."


class PdfSplitService:
    def extract_pages(
        self,
        input_path: str | Path,
        page_numbers: list[int],
        output_path: str | Path,
    ) -> Path:
        source = Path(input_path)
        target = Path(output_path)

        with self._open(source) as pdf:
            require_different_file(source, target, _SAME_FILE)

            return self._write(pdf, page_numbers, target)

    def split_into_parts(
        self,
        input_path: str | Path,
        part_count: int,
        output_dir: str | Path,
        base_name: str = "split",
    ) -> list[Path]:
        if part_count < _MIN_PARTS:
            raise ValueError("PDF en az iki parçaya bölünmelidir.")

        def equal_parts(total_pages: int) -> list[Sequence[int]]:
            if part_count > total_pages:
                raise ValueError(
                    "Parça sayısı toplam sayfa sayısından büyük olamaz."
                )

            size, remainder = divmod(total_pages, part_count)
            # İlk `remainder` parça birer sayfa fazla alır.
            starts = [
                part * size + min(part, remainder)
                for part in range(part_count + 1)
            ]

            return [
                range(start + 1, end + 1)
                for start, end in pairwise(starts)
            ]

        return self._split(
            Path(input_path),
            equal_parts,
            Path(output_dir),
            f"{base_name}_part",
        )

    def split_by_groups(
        self,
        input_path: str | Path,
        page_groups: list[list[int]],
        output_dir: str | Path,
        base_name: str = "split",
    ) -> list[Path]:
        if not page_groups:
            raise ValueError("En az bir sayfa grubu gereklidir.")

        if not all(page_groups):
            raise ValueError("Sayfa grupları boş olamaz.")

        return self._split(
            Path(input_path),
            lambda total_pages: page_groups,
            Path(output_dir),
            f"{base_name}_group",
        )

    def _split(
        self,
        source: Path,
        plan: Callable[[int], Sequence[Sequence[int]]],
        directory: Path,
        prefix: str,
    ) -> list[Path]:
        with self._open(source) as pdf, all_or_nothing() as published:
            groups = plan(len(pdf.pages))

            for number, page_numbers in enumerate(groups, start=1):
                target = directory / f"{prefix}_{number}.pdf"
                require_different_file(source, target, _SAME_FILE)
                published.append(self._write(pdf, page_numbers, target))

            return published

    @contextmanager
    def _open(self, source: Path) -> Iterator[Pdf]:
        require_pdf_file(
            source,
            "Bölünecek PDF bulunamadı",
            "Yalnızca PDF dosyaları bölünebilir",
        )

        with open_unencrypted(
            source, f"Şifreli PDF bölünemez: {source.name}"
        ) as pdf:
            yield pdf

    def _write(
        self, pdf: Pdf, page_numbers: Sequence[int], target: Path
    ) -> Path:
        if not page_numbers:
            raise ValueError("En az bir sayfa seçilmelidir.")

        for number in page_numbers:
            require_page(number, pdf, "Geçersiz sayfa numarası")

        return write_pages(
            [SourcePage(pdf, number - 1) for number in page_numbers], target
        )
