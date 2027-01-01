"""Açık bir belge: PDF nesnelerinin tek sahibi."""

from pathlib import Path
from typing import Self
from uuid import uuid4

import pikepdf
from pypdf import PdfReader

from pdf_reme.domain.document.refusal import (
    DocumentRefusalReason,
    DocumentRefusedError,
)
from pdf_reme.domain.document.source import (
    PageReference,
    ResourceReference,
)
from pdf_reme.infrastructure.pdf.document_source import (
    FileFingerprint,
    check_source_file,
    is_read_failure,
    is_source_unchanged,
    open_document,
    source_fingerprint,
)
from pdf_reme.infrastructure.pdf.page_tree import has_complete_pages
from pdf_reme.infrastructure.pdf.pypdf_errors import PDF_READ_ERRORS


class DocumentClosedError(Exception):
    """Kapanmış belgenin kullanılması bir program hatasıdır; bozuk PDF için
    yakalanan `RuntimeError` ailesinden değildir."""


class OpenedDocument:
    """`with` ile kullanılır. Sayfalara yalnızca bu açılışın verdiği
    referansla ulaşılır; kapandıktan sonra hiçbir sayfa verilmez.

    pikepdf nesneleri iş parçacığı güvenli değildir ve belge kapanınca
    okunamaz: aynı iş parçacığında kullanılır, dışarıya yalnızca domain
    modeli verilir."""

    def __init__(
        self, source: Path, pdf: pikepdf.Pdf, fingerprint: FileFingerprint
    ) -> None:
        self._source = source
        self._pdf: pikepdf.Pdf | None = pdf
        self._fingerprint = fingerprint
        self._document_id = uuid4()
        # Sayfaya numarasıyla ulaşılır; başta numara dosyadaki sıradır.
        self._pages: dict[int, pikepdf.Page] = dict(enumerate(pdf.pages))

    @classmethod
    def open(
        cls, source: Path, *, allow_encrypted: bool, allow_signed: bool
    ) -> Self:
        """Dosya bulunamazsa FileNotFoundError, PDF değilse ValueError,
        belge uygun değilse DocumentRefusedError verir."""
        check_source_file(source)
        fingerprint = source_fingerprint(source)
        pdf = open_document(
            source,
            allow_encrypted=allow_encrypted,
            allow_signed=allow_signed,
        )

        return cls._checked(source, pdf, fingerprint)

    @classmethod
    def open_for_pages(cls, source: Path) -> Self:
        """Yalnızca sayfaları düzenlenecek belge: imza, onarım uyarısı ve çözme
        sınırı engel değildir. Parolalı belge bununla açılmaz; çağıran önce
        `open` ile eler."""
        check_source_file(source)
        fingerprint = source_fingerprint(source)

        return cls._checked(source, pikepdf.open(source), fingerprint)

    @classmethod
    def _checked(
        cls, source: Path, pdf: pikepdf.Pdf, fingerprint: FileFingerprint
    ) -> Self:
        try:
            if not len(pdf.pages):
                raise DocumentRefusedError(DocumentRefusalReason.CORRUPT)

            _ensure_complete_pages(source, pdf)
            document = cls(source, pdf, fingerprint)
            document.ensure_source_unchanged()
        except BaseException:
            pdf.close()
            raise

        return document

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        if self._pdf is not None:
            self._pdf.close()
            self._pdf = None

    @property
    def is_closed(self) -> bool:
        return self._pdf is None

    @property
    def source(self) -> Path:
        return self._source

    @property
    def page_count(self) -> int:
        """Dosyadaki sayfa sayısı."""
        return len(self._open_pdf().pages)

    @property
    def catalog(self) -> pikepdf.Object:
        """Belge kataloğu: katman ayarları ve etiket ağacı oradadır."""
        return self._open_pdf().Root

    def page_reference(self, index: int) -> PageReference:
        """Sayfanın güncel kimliği."""
        reference = PageReference(
            self._document_id, index, self._revision(index)
        )
        self.page_object(index)

        return reference

    def page(self, reference: PageReference) -> pikepdf.Page:
        """Başka belgeye veya eski sürüme ait referans için
        StaleReferenceError verir."""
        self._open_pdf()
        index = reference.index
        reference.ensure_current(
            PageReference(self._document_id, index, self._revision(index))
        )

        return self.page_object(index)

    def page_object(self, index: int) -> pikepdf.Page:
        """Sürümüne bakılmadan sayfa; yoksa IndexError."""
        self._open_pdf()

        if index not in self._pages:
            raise IndexError(f"Sayfa yok: {index}")

        return self._pages[index]

    def resource(self, reference: ResourceReference) -> pikepdf.Object:
        """Numarası olan kaynağın kendisi. Referans güncel değilse
        StaleReferenceError verir."""
        self.page(reference.page)
        identity = reference.object_id

        return self._open_pdf().get_object(
            identity.number, identity.generation
        )

    def ensure_source_unchanged(self) -> None:
        if not is_source_unchanged(self._source, self._fingerprint):
            raise DocumentRefusedError(DocumentRefusalReason.CHANGED)

    def _revision(self, index: int) -> int:
        """Salt okunur belgede sayfanın tek sürümü vardır."""
        return 0

    def _open_pdf(self) -> pikepdf.Pdf:
        if self._pdf is None:
            raise DocumentClosedError("Belge kapatıldı.")

        return self._pdf


def _ensure_complete_pages(source: Path, pdf: pikepdf.Pdf) -> None:
    with source.open("rb") as stream:
        try:
            complete = has_complete_pages(PdfReader(stream), pdf)
        except PDF_READ_ERRORS as error:
            if is_read_failure(error):
                raise

            raise DocumentRefusedError(
                DocumentRefusalReason.CORRUPT
            ) from error

    if not complete:
        raise DocumentRefusedError(DocumentRefusalReason.CORRUPT)
