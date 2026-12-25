from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager, suppress
from pathlib import Path

import pikepdf
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pdf_reme.domain.repositories.document_repository import DocumentRepository
from pdf_reme.infrastructure.database.models.document import Document
from pdf_reme.infrastructure.database.repositories.document_repository import (
    SQLAlchemyDocumentRepository,
)
from pdf_reme.infrastructure.filesystem.file_hash import calculate_sha256
from pdf_reme.infrastructure.filesystem.file_names import (
    checked_file_name,
    shortened_stem,
    unique_path,
    unique_stem,
)
from pdf_reme.infrastructure.pdf.staged_output import all_or_nothing
from pdf_reme.shared.paths.app_paths import AppPaths

_PDF_SUFFIX = ".pdf"


class GeneratedDocuments:
    """Araçların ürettiği dosyaların adı ve kütüphane kaydı."""

    def __init__(
        self, repository: DocumentRepository, paths: AppPaths
    ) -> None:
        self._repository = repository
        self._directory = paths.generated_dir

    def pdf_path(self, display_name: str) -> Path:
        """Kullanıcının verdiği adla, var olmayan bir PDF yolu."""
        name = checked_file_name(display_name)

        if not name.lower().endswith(_PDF_SUFFIX):
            name += _PDF_SUFFIX

        self._directory.mkdir(parents=True, exist_ok=True)

        return unique_path(self._directory, name)

    def series_stem(self, base_name: str, suffix: str) -> str:
        """Numaralı dosyaların ortak adı. Aynı adla başlayan dosya varsa
        ek alır: iki işin parçaları karışmasın."""
        name = checked_file_name(base_name)

        if name.lower().endswith(suffix):
            name = checked_file_name(name[: -len(suffix)])

        self._directory.mkdir(parents=True, exist_ok=True)
        stem = shortened_stem(self._directory, name, suffix)
        prefix = f"{stem}_".lower()

        if any(
            item.name.lower().startswith(prefix)
            and item.suffix.lower() == suffix
            for item in self._directory.iterdir()
        ):
            return unique_stem(stem)

        return stem

    def add_pdf(
        self,
        path: Path,
        generation_type: str,
        page_count: int | None = None,
    ) -> Document:
        """Yayınlanmış PDF'i kaydeder; kaydedilemezse dosya silinir."""
        return self.add_all([path], generation_type, page_count)[0]

    def add_all(
        self,
        paths: Sequence[Path],
        generation_type: str,
        page_count: int | None = None,
    ) -> list[Document]:
        """Biri bile kaydedilemezse dosyaların ve kayıtların hiçbiri
        kalmaz."""
        documents: list[Document] = []

        with all_or_nothing() as files:
            files.extend(paths)

            try:
                for path in paths:
                    documents.append(
                        self._repository.add(
                            _document(path, generation_type, page_count)
                        )
                    )
            except Exception:
                for document in documents:
                    # Temizlik hatası asıl hatayı gizlemesin.
                    with suppress(SQLAlchemyError):
                        self._repository.delete(document.id)

                raise

        return documents


def _document(
    path: Path, generation_type: str, page_count: int | None
) -> Document:
    is_pdf = path.suffix.lower() == _PDF_SUFFIX

    if is_pdf and page_count is None:
        with pikepdf.open(path) as pdf:
            page_count = len(pdf.pages)

    return Document(
        display_name=path.name,
        stored_path=str(path),
        original_path=None,
        document_type="pdf" if is_pdf else "image",
        library_section="generated",
        generation_type=generation_type,
        sha256=calculate_sha256(path),
        file_size=path.stat().st_size,
        page_count=page_count,
        is_favorite=False,
        status="active",
    )


@contextmanager
def adding_documents(
    scope: AbstractContextManager[Session],
) -> Iterator[DocumentRepository]:
    """Belge ekleyen işin repository'si. İş veya commit başarısız olursa
    eklenen belgelerin dosyaları da silinir; kayıtsız dosya kütüphanede
    görünmeden yer kaplamasın."""
    with all_or_nothing() as files, scope as session:
        yield _FileTrackingRepository(session, files)


class _FileTrackingRepository(SQLAlchemyDocumentRepository):
    def __init__(self, session: Session, files: list[Path]) -> None:
        super().__init__(session)

        self._files = files

    def add(self, document: Document) -> Document:
        added = super().add(document)
        self._files.append(Path(document.stored_path))

        return added
