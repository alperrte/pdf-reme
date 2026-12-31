"""Düzenleme oturumunun PDF tarafı.

Her değişiklik uygulanmadan önce sayfanın tek sayfalık kopyasında bağımsız
olarak denetlenir. Kaydedilen dosyanın sayfaları bu denetlenmiş kopyalarla
karşılaştırılır."""

from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from hashlib import file_digest
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Self

from pdf_reme.application.editing.backend import AppliedEdit, CancelCheck
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.result import EditResult, FontPolicy
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.source import PageReference
from pdf_reme.infrastructure.pdf.content.page_content_reader import (
    read_page_content,
)
from pdf_reme.infrastructure.pdf.editing.edit_check import check_text_edit
from pdf_reme.infrastructure.pdf.editing.page_extract import extract_page
from pdf_reme.infrastructure.pdf.editing.save_check import (
    VerifiedPage,
    check_saved_output,
)
from pdf_reme.infrastructure.pdf.editing.text_writer import write_text
from pdf_reme.infrastructure.pdf.editing.working_document import (
    PageObjects,
    WorkingDocument,
)
from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher

_DIGEST = "sha256"


@dataclass(frozen=True, slots=True, eq=False)
class PdfPageState:
    objects: PageObjects
    # Denetlenen tek sayfalık kopyanın özeti. Kopya sonradan yeniden
    # üretilince aynı sayfa olduğu bununla kanıtlanır.
    digest: bytes


@dataclass(frozen=True, slots=True)
class _Extract:
    state: PdfPageState
    path: Path


class PdfDocumentEditor:
    def __init__(self, source: Path, document: WorkingDocument) -> None:
        self._source = source
        self._document = document
        # Windows, geçici klasördeki açık dosyayı sildirmez; kapanışta kalan
        # dosya oturumun sonucunu bozmamalıdır.
        self._folder = TemporaryDirectory(
            prefix="pdf_reme_edit_", ignore_cleanup_errors=True
        )
        self._file_numbers = count()
        self._original: dict[int, PdfPageState] = {}
        self._current: dict[int, PdfPageState] = {}
        # Dokunulan her sayfanın yalnızca güncel kopyası saklanır.
        self._extracts: dict[int, _Extract] = {}

    @classmethod
    def open(cls, source: Path) -> Self:
        """Şifreli, imzalı ve bozuk belge DocumentRefusedError verir."""
        return cls(
            source,
            WorkingDocument.open(
                source, allow_encrypted=False, allow_signed=False
            ),
        )

    def close(self) -> None:
        self._document.close()
        self._folder.cleanup()

    @property
    def page_count(self) -> int:
        return self._document.page_count

    def page_reference(self, index: int) -> PageReference:
        return self._document.page_reference(index)

    def read_page(
        self, reference: PageReference, check_cancelled: CancelCheck
    ) -> PageContent:
        return read_page_content(
            self._document, reference, check_cancelled=check_cancelled
        )

    def replace_text(
        self,
        content: PageContent,
        selected: Sequence[int],
        text: str,
        policy: FontPolicy,
        check_cancelled: CancelCheck,
    ) -> AppliedEdit:
        index = content.page.index
        objects = self._document.objects(content.page)
        self._document.ensure_source_unchanged()
        glyphs = [content.glyphs[position] for position in selected]
        before = self._current_extract(index, objects)
        after = self._new_path()

        try:
            written = write_text(
                self._document,
                content,
                glyphs,
                text,
                policy,
                check_cancelled,
            )
            extract_page(self._document.pdf, index, after)
            check_text_edit(
                before.path,
                after,
                glyphs,
                text,
                policy,
                check_cancelled=check_cancelled,
            )
            state = PdfPageState(
                self._document.objects(content.page), _digest(after)
            )
            self._document.ensure_source_unchanged()
        except BaseException:
            self._document.put(index, objects)
            _discard(after)
            raise

        self._current[index] = state
        self._extracts[index] = _Extract(state, after)
        _discard(before.path)

        return AppliedEdit(
            before.state,
            state,
            EditResult(
                page=self._document.commit(index),
                original_font=written.original_font,
                substitute_fonts=written.substitute_fonts,
                lost_italic=written.lost_italic,
                old_width=written.old_width,
                new_width=written.new_width,
                moved_following_text=written.moved_following_text,
            ),
        )

    def restore(self, index: int, state: PdfPageState) -> PageReference:
        self._document.ensure_source_unchanged()
        self._document.put(index, state.objects)
        self._current[index] = state

        return self._document.commit(index)

    def restore_all(self) -> None:
        for index, state in self._original.items():
            if self._current[index] is not state:
                self.restore(index, state)

    def save(self, target: Path, check_cancelled: CancelCheck) -> None:
        self._document.ensure_source_unchanged()

        publisher = OutputPublisher()
        publisher.ensure_absent(target)
        candidate = self._new_path()

        try:
            self._document.pdf.save(candidate, fix_metadata_version=False)
            check_cancelled()
            digest = _digest(candidate)
            check_saved_output(
                self._source,
                candidate,
                {
                    index: VerifiedPage(
                        self._current_extract(index, state.objects).path
                    )
                    for index, state in self._current.items()
                    if state is not self._original[index]
                },
                check_cancelled=check_cancelled,
            )
            self._document.ensure_source_unchanged()
            check_cancelled()
            # Denetlenen baytlardan başkası yayımlanmaz.
            publisher.publish(candidate, target, sha256=digest)
        finally:
            _discard(candidate)

    def _current_extract(self, index: int, objects: PageObjects) -> _Extract:
        state = self._current.get(index)
        extract = self._extracts.get(index)

        if extract is not None and extract.state is state:
            return extract

        path = self._new_path()
        extract_page(self._document.pdf, index, path)
        digest = _digest(path)

        if state is None:
            state = PdfPageState(objects, digest)
            self._original[index] = self._current[index] = state
        elif state.digest != digest:
            _discard(path)
            raise EditRefusedError(EditRefusalReason.DOCUMENT_CHANGED)

        if extract is not None:
            _discard(extract.path)

        self._extracts[index] = extract = _Extract(state, path)

        return extract

    def _new_path(self) -> Path:
        return Path(self._folder.name) / f"{next(self._file_numbers)}.pdf"


def _digest(path: Path) -> bytes:
    with path.open("rb") as stream:
        return file_digest(stream, _DIGEST).digest()


def _discard(path: Path) -> None:
    # Kilitli dosya klasörle birlikte silinir.
    with suppress(OSError):
        path.unlink(missing_ok=True)
