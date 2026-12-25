from pathlib import Path

from pdf_reme.infrastructure.filesystem.file_names import unique_path
from pdf_reme.infrastructure.filesystem.library_path_resolver import (
    resolve_import_directory,
)
from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher
from pdf_reme.shared.paths.app_paths import AppPaths


def copy_file_to_library(
    source_path: str | Path,
    document_type: str,
    paths: AppPaths,
) -> Path:
    source = Path(source_path)

    if not source.is_file():
        raise FileNotFoundError(
            f"Kaynak dosya bulunamadı: {source}"
        )

    target_directory = resolve_import_directory(
        document_type,
        paths,
    )

    target_path = unique_path(target_directory, source.name)

    OutputPublisher().publish(source, target_path)

    return target_path
