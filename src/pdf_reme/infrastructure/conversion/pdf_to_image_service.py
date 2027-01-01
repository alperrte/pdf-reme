from collections.abc import Callable
from pathlib import Path

from pypdf import PdfReader
from PySide6.QtCore import QSize
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.compression.errors import CompressionErrorReason
from pdf_reme.infrastructure.pdf.drawable_images import is_drawable
from pdf_reme.infrastructure.pdf.page_count import read_page_count
from pdf_reme.infrastructure.pdf.page_drawing import draw_page
from pdf_reme.infrastructure.pdf.pdf_source import source_rejected
from pdf_reme.infrastructure.pdf.staged_output import (
    all_or_nothing,
    staged_output,
)


class PdfToImageService:
    def convert_to_jpg(
        self,
        input_path: str | Path,
        output_dir: str | Path,
        base_name: str,
        page_numbers: list[int] | None = None,
        dpi: int = 150,
        quality: int = 90,
        on_page: Callable[[int], None] | None = None,
    ) -> list[Path]:
        """`on_page`, her sayfadan sonra yazılan sayfa sayısıyla çağrılır."""
        source_path = Path(input_path)
        target_dir = Path(output_dir)

        self._validate_source(source_path)

        if dpi < 72 or dpi > 600:
            raise ValueError(
                "DPI değeri 72 ile 600 arasında olmalıdır."
            )

        if quality < 1 or quality > 100:
            raise ValueError(
                "JPG kalite değeri 1 ile 100 arasında olmalıdır."
            )

        clean_base_name = base_name.strip()

        if not clean_base_name:
            raise ValueError(
                "Çıktı için temel dosya adı gereklidir."
            )

        reader = PdfReader(str(source_path))

        if reader.is_encrypted:
            raise ValueError(
                "Şifreli PDF doğrudan JPG formatına dönüştürülemez."
            )

        total_pages = read_page_count(source_path, reader)

        selected_pages = self._resolve_pages(
            page_numbers=page_numbers,
            total_pages=total_pages,
        )

        if not is_drawable(source_path):
            raise ValueError(f"PDF görüntülenemedi: {source_path.name}")

        document = QPdfDocument()

        error = document.load(
            str(source_path)
        )

        if error != QPdfDocument.Error.None_:
            document.close()
            raise ValueError(
                f"PDF görüntülenemedi: {source_path.name}"
            )

        scale = dpi / 72.0

        try:
            # Sayfaları çizen okuyucu da aynı sayfaları görmelidir.
            if document.pageCount() != total_pages:
                raise source_rejected(CompressionErrorReason.SOURCE_CORRUPT)

            with all_or_nothing() as output_paths:
                for page_number in selected_pages:
                    page_index = page_number - 1
                    point_size = document.pagePointSize(page_index)
                    image = draw_page(
                        document,
                        page_index,
                        QSize(
                            max(1, round(point_size.width() * scale)),
                            max(1, round(point_size.height() * scale)),
                        ),
                    )

                    if image.isNull():
                        raise RuntimeError(
                            "PDF sayfası görüntüye "
                            f"dönüştürülemedi: {page_number}"
                        )

                    output_path = (
                        target_dir
                        / f"{clean_base_name}_page_{page_number}.jpg"
                    )

                    with staged_output(output_path) as candidate:
                        self._save_image(
                            image=image,
                            output_path=candidate,
                            quality=quality,
                        )

                    output_paths.append(output_path)

                    if on_page is not None:
                        on_page(len(output_paths))

                return output_paths
        finally:
            document.close()

    def _resolve_pages(
        self,
        page_numbers: list[int] | None,
        total_pages: int,
    ) -> list[int]:
        if total_pages <= 0:
            raise ValueError(
                "PDF içerisinde sayfa bulunamadı."
            )

        if page_numbers is None:
            return list(
                range(1, total_pages + 1)
            )

        if not page_numbers:
            raise ValueError(
                "En az bir PDF sayfası seçilmelidir."
            )

        resolved_pages: list[int] = []
        seen: set[int] = set()

        for page_number in page_numbers:
            if (
                page_number < 1
                or page_number > total_pages
            ):
                raise ValueError(
                    "Geçersiz sayfa numarası: "
                    f"{page_number}"
                )

            if page_number not in seen:
                seen.add(page_number)
                resolved_pages.append(
                    page_number
                )

        return resolved_pages

    def _validate_source(
        self,
        source_path: Path,
    ) -> None:
        if not source_path.exists():
            raise FileNotFoundError(
                f"PDF bulunamadı: {source_path}"
            )

        if not source_path.is_file():
            raise ValueError(
                "PDF kaynağı bir dosya olmalıdır."
            )

        if (
            source_path.suffix.lower()
            != ".pdf"
        ):
            raise ValueError(
                "Yalnızca PDF dosyaları "
                "JPG formatına dönüştürülebilir."
            )

    def _save_image(
        self,
        image,
        output_path: Path,
        quality: int,
    ) -> None:
        success = image.save(
            str(output_path),
            "JPG",
            quality,
        )

        if not success:
            raise RuntimeError(
                "JPG dosyası kaydedilemedi: "
                f"{output_path.name}"
            )