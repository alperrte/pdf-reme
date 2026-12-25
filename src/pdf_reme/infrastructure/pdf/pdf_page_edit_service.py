from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from pikepdf import Pdf

from pdf_reme.infrastructure.pdf.page_assembler import (
    SourcePage,
    blank_page_like,
    write_pages,
)
from pdf_reme.infrastructure.pdf.pdf_sources import (
    open_unencrypted,
    require_different_file,
    require_page,
    require_pdf_file,
)

_FULL_TURN = 360
_QUARTER_TURN = 90
_INVALID_PAGE = "Geçersiz sayfa numarası"


class PdfPageEditService:
    def reorder_pages(
        self,
        input_path: str | Path,
        page_order: list[int],
        output_path: str | Path,
    ) -> Path:
        with self._open(input_path, output_path) as pdf:
            if not page_order:
                raise ValueError("Sayfa sıralaması boş olamaz.")

            if sorted(page_order) != list(range(1, len(pdf.pages) + 1)):
                raise ValueError(
                    "Yeni sayfa sıralaması belgedeki tüm sayfaları "
                    "tam olarak bir kez içermelidir."
                )

            return write_pages(
                [SourcePage(pdf, number - 1) for number in page_order],
                Path(output_path),
            )

    def swap_pages(
        self,
        input_path: str | Path,
        first_page: int,
        second_page: int,
        output_path: str | Path,
    ) -> Path:
        with self._open(input_path, output_path) as pdf:
            for number in (first_page, second_page):
                require_page(number, pdf, _INVALID_PAGE)

            if first_page == second_page:
                raise ValueError(
                    "Yer değiştirilecek sayfalar farklı olmalıdır."
                )

            parts = _all_pages(pdf)
            first, second = first_page - 1, second_page - 1
            parts[first], parts[second] = parts[second], parts[first]

            return write_pages(parts, Path(output_path))

    def delete_pages(
        self,
        input_path: str | Path,
        page_numbers: list[int],
        output_path: str | Path,
    ) -> Path:
        with self._open(input_path, output_path) as pdf:
            deleted = _selected(
                page_numbers,
                pdf,
                "Silinecek en az bir sayfa seçilmelidir.",
                _INVALID_PAGE,
            )

            if len(deleted) == len(pdf.pages):
                raise ValueError("PDF içerisindeki tüm sayfalar silinemez.")

            return write_pages(
                [
                    page
                    for number, page in enumerate(_all_pages(pdf), start=1)
                    if number not in deleted
                ],
                Path(output_path),
            )

    def rotate_pages(
        self,
        input_path: str | Path,
        page_numbers: list[int],
        degrees: int,
        output_path: str | Path,
    ) -> Path:
        if degrees % _QUARTER_TURN:
            raise ValueError("Döndürme açısı 90 derecenin katı olmalıdır.")

        angle = degrees % _FULL_TURN

        if not angle:
            raise ValueError(
                "Döndürme açısı 90, 180 veya 270 derece olmalıdır."
            )

        with self._open(input_path, output_path) as pdf:
            rotated = _selected(
                page_numbers,
                pdf,
                "Döndürülecek en az bir sayfa seçilmelidir.",
                _INVALID_PAGE,
            )

            return write_pages(
                [
                    SourcePage(pdf, index, angle if index + 1 in rotated else 0)
                    for index in range(len(pdf.pages))
                ],
                Path(output_path),
            )

    def duplicate_pages(
        self,
        input_path: str | Path,
        page_numbers: list[int],
        output_path: str | Path,
    ) -> Path:
        with self._open(input_path, output_path) as pdf:
            duplicated = _selected(
                page_numbers,
                pdf,
                "Çoğaltılacak en az bir sayfa seçilmelidir.",
                _INVALID_PAGE,
            )

            return write_pages(
                [
                    page
                    for number, page in enumerate(_all_pages(pdf), start=1)
                    for _ in range(2 if number in duplicated else 1)
                ],
                Path(output_path),
            )

    def insert_pages(
        self,
        input_path: str | Path,
        insert_pdf_path: str | Path,
        source_page_numbers: list[int],
        after_page: int,
        output_path: str | Path,
    ) -> Path:
        insert_path = Path(insert_pdf_path)
        _require_source(insert_path)
        require_different_file(
            insert_path,
            Path(output_path),
            "Çıktı dosyası eklenecek PDF ile aynı olamaz.",
        )

        with self._open(input_path, output_path) as pdf, open_unencrypted(
            insert_path, "Şifreli PDF dosyalarından sayfa eklenemez."
        ) as inserted:
            _require_position(after_page, pdf)
            numbers = _selected(
                source_page_numbers,
                inserted,
                "Eklenecek en az bir sayfa seçilmelidir.",
                "Geçersiz kaynak sayfa numarası",
            )
            parts = _all_pages(pdf)
            parts[after_page:after_page] = [
                SourcePage(inserted, number - 1) for number in numbers
            ]

            return write_pages(parts, Path(output_path))

    def insert_blank_page(
        self,
        input_path: str | Path,
        after_page: int,
        output_path: str | Path,
    ) -> Path:
        with self._open(input_path, output_path) as pdf:
            if not len(pdf.pages):
                raise ValueError("Sayfasız PDF düzenlenemez.")

            _require_position(after_page, pdf)
            neighbour = pdf.pages[max(after_page - 1, 0)]

            parts = _all_pages(pdf)
            parts.insert(after_page, blank_page_like(neighbour))

            return write_pages(parts, Path(output_path))

    @contextmanager
    def _open(
        self, input_path: str | Path, output_path: str | Path
    ) -> Iterator[Pdf]:
        source = Path(input_path)
        _require_source(source)
        require_different_file(
            source,
            Path(output_path),
            "Çıktı dosyası kaynak PDF ile aynı olamaz.",
        )

        with open_unencrypted(
            source, f"Şifreli PDF düzenlenemez: {source.name}"
        ) as pdf:
            yield pdf


def _require_source(path: Path) -> None:
    require_pdf_file(
        path,
        "Düzenlenecek PDF bulunamadı",
        "Yalnızca PDF dosyaları düzenlenebilir",
    )


def _require_position(after_page: int, pdf: Pdf) -> None:
    if not 0 <= after_page <= len(pdf.pages):
        raise ValueError(f"Geçersiz ekleme konumu: {after_page}")


def _all_pages(pdf: Pdf) -> list[SourcePage]:
    return [SourcePage(pdf, index) for index in range(len(pdf.pages))]


def _selected(
    page_numbers: Sequence[int], pdf: Pdf, none_message: str, invalid: str
) -> dict[int, None]:
    """Seçilen sayfalar, tekrarsız ve verilen sırayla."""
    if not page_numbers:
        raise ValueError(none_message)

    for number in page_numbers:
        require_page(number, pdf, invalid)

    return dict.fromkeys(page_numbers)
