from contextlib import ExitStack
from pathlib import Path

from pdf_reme.infrastructure.pdf.page_assembler import (
    SourcePage,
    write_pages,
)
from pdf_reme.infrastructure.pdf.pdf_sources import (
    open_unencrypted,
    require_different_file,
    require_pdf_file,
)

_MIN_FILES = 2


class PdfMergeService:
    def merge(
        self,
        input_paths: list[str | Path],
        output_path: str | Path,
    ) -> Path:
        if len(input_paths) < _MIN_FILES:
            raise ValueError(
                "PDF birleştirme işlemi için en az iki dosya gereklidir."
            )

        sources = [Path(path) for path in input_paths]
        target = Path(output_path)

        for source in sources:
            require_pdf_file(
                source,
                "Birleştirilecek PDF bulunamadı",
                "Yalnızca PDF dosyaları birleştirilebilir",
            )
            require_different_file(
                source,
                target,
                "Çıktı dosyası kaynak PDF dosyalarından biri olamaz.",
            )

        with ExitStack() as opened:
            parts = []

            for source in sources:
                pdf = opened.enter_context(
                    open_unencrypted(
                        source,
                        f"Şifreli PDF birleştirilemez: {source.name}",
                    )
                )
                parts.extend(
                    SourcePage(pdf, index) for index in range(len(pdf.pages))
                )

            return write_pages(parts, target)
