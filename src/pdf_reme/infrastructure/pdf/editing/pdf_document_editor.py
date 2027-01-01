"""Düzenleme oturumunun PDF tarafı.

Metin değişikliği uygulanmadan önce sayfanın tek sayfalık kopyasında bağımsız
olarak denetlenir. Yalnızca metin değiştiyse belge olduğu gibi yazılır; sayfa
işlemi varsa V1'in kurucusuyla yeniden kurulur. İki yolda da dosya yayından
önce oturumdaki sayfalarla karşılaştırılır.

Oturum boyunca sayfa ağaçları değiştirilmez: sıra oturumdadır, sayfalara
numarasıyla ulaşılır. Eklenen her PDF kendi belgesi olarak açık kalır."""

from collections import deque
from collections.abc import (
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, replace
from hashlib import file_digest
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Self
from uuid import uuid4
from weakref import WeakSet

import pikepdf
from pikepdf import Object, Stream

from pdf_reme.application.editing.backend import (
    CancelCheck,
    PageChange,
    PreparedEdit,
)
from pdf_reme.application.editing.images import (
    ExportLoss,
    ExportMode,
    ImageChange,
    ImageDescription,
    ImagePlacement,
    NewImage,
    PageImage,
    Picture,
)
from pdf_reme.application.editing.new_text import (
    NewText,
    PlacedText,
    SelectedStyle,
    TextFormat,
)
from pdf_reme.application.editing.pages import (
    PageEditError,
    PageEditReason,
    PageId,
    PageKind,
    PageOrigin,
    RenderSource,
    SessionPage,
)
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.application.editing.result import EditResult, FontPolicy
from pdf_reme.application.editing.session import EditingSession
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.refusal import (
    DocumentRefusalReason,
    DocumentRefusedError,
)
from pdf_reme.domain.document.source import (
    PageReference,
    StaleReferenceError,
)
from pdf_reme.infrastructure.pdf.content.page_content_reader import (
    read_page_content,
)
from pdf_reme.infrastructure.pdf.drawable_images import is_drawable
from pdf_reme.infrastructure.pdf.editing.added_text import (
    added_text_index,
    base_objects,
    measure_new_text,
    write_added_texts,
)
from pdf_reme.infrastructure.pdf.editing.added_text_check import (
    check_added_texts,
)
from pdf_reme.infrastructure.pdf.editing.edit_check import check_text_edit
from pdf_reme.infrastructure.pdf.editing.image_access import (
    CopiedImage,
    copy_image,
    describe_image,
    ensure_change_allowed,
    ensure_visible_size,
    image_pixels,
    stored_image,
    write_image,
)
from pdf_reme.infrastructure.pdf.editing.image_edit_check import (
    ExpectedImage,
    check_image_edit,
)
from pdf_reme.infrastructure.pdf.editing.image_pixels import as_picture
from pdf_reme.infrastructure.pdf.editing.image_writer import (
    change_image,
    delete_image,
    insert_image,
    page_images,
)
from pdf_reme.infrastructure.pdf.editing.new_image import load_image
from pdf_reme.infrastructure.pdf.editing.page_extract import (
    extract_page_object,
    imported,
)
from pdf_reme.infrastructure.pdf.editing.save_check import (
    SessionPageCheck,
    VerifiedPage,
    check_assembled_output,
    check_saved_output,
)
from pdf_reme.infrastructure.pdf.editing.text_writer import (
    describe_text,
    write_text,
)
from pdf_reme.infrastructure.pdf.editing.working_document import (
    ObjectNumber,
    PageObjects,
    WorkingDocument,
)
from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher
from pdf_reme.infrastructure.pdf.page_assembler import (
    BlankPage,
    SourcePage,
    assemble,
    blank_page_like,
    save_assembled,
)
from pdf_reme.infrastructure.pdf.page_geometry_reader import (
    read_page_geometry,
)

_DIGEST = "sha256"
_QUARTER_TURN = 90
_FULL_TURN = 360
# Çizen iş parçacığı yerine yenisi yazılan kopyayı henüz açmamış olabilir.
_RETIRED_EXTRACTS = 16
# Metni değiştirilemese de V1'deki gibi sayfaları düzenlenebilen belgeler.
_PAGES_ONLY = frozenset(
    {
        DocumentRefusalReason.SIGNED,
        DocumentRefusalReason.CORRUPT,
        DocumentRefusalReason.TOO_LARGE,
    }
)
# Belgenin sayfa ağacında kendisi bulunmayan sayfalar.
_DETACHED = frozenset({PageKind.BLANK, PageKind.DUPLICATE})


@dataclass(slots=True, eq=False)
class PdfPageState:
    objects: PageObjects
    # Sayfanın /Rotate girdisi; yoksa None.
    rotate: Object | int | None
    # `objects`, eklenen metinler olmadan; metin yoksa `objects`'in kendisi.
    base: PageObjects
    texts: tuple[NewText, ...] = ()
    # Tek sayfalık kopyanın özeti; ilk kopyada veya metin denetiminde yazılır.
    # Kopya sonradan yeniden üretilince aynı sayfa olduğu bununla kanıtlanır.
    digest: bytes | None = None
    # Halin kullandığı, belgeye sonradan eklenmiş nesneler; ilk sorulduğunda
    # yazılır.
    added: frozenset[ObjectNumber] | None = None


@dataclass(slots=True, eq=False)
class _Page:
    document: WorkingDocument
    # Belgenin sayfa ağacındaki sırası; boş sayfada ve kopyasında yoktur.
    base: int | None
    origin: PageOrigin
    restriction: DocumentRefusalReason | None
    # İçeriği doğrulama gerektirmeyen hal: dosyadaki sayfa veya boş sayfa.
    baseline: PdfPageState
    # Sayfanın oturuma girdiği hal.
    initial: PdfPageState
    current: PdfPageState

    @property
    def has_new_content(self) -> bool:
        return self.current.objects is not self.baseline.objects

    @property
    def is_as_in_file(self) -> bool:
        return (
            self.base is not None
            and not self.has_new_content
            and _angle(self.current.rotate) == _angle(self.baseline.rotate)
        )


@dataclass(frozen=True, slots=True)
class _Extract:
    state: PdfPageState
    path: Path


class _Attempt:
    """Uygulanana kadar sayfayı değiştirmeyen bir düzenleme."""

    def __init__(self, page: PageId, record: _Page, folder: Path) -> None:
        self.edit: PreparedEdit | None = None
        # Belgeye eklediği veriler.
        self.streams: list[Stream] = []
        self._page = page
        self._record = record
        self._folder = folder
        self._paths: list[Path] = []

    def extract(self, objects: PageObjects) -> Path:
        """Sayfanın `objects` ile tek sayfalık kopyası."""
        path = self._folder / f"{uuid4().hex}.pdf"
        self._paths.append(path)
        document = self._record.document
        document.put(self._page, objects)
        extract_page_object(
            document.pdf, document.page_object(self._page).obj, path
        )

        return path

    def prepared(
        self,
        state: PdfPageState,
        extract: Path,
        result: EditResult | None = None,
    ) -> PreparedEdit:
        state.digest = _digest(extract)
        self._record.document.ensure_source_unchanged()
        self.edit = PreparedEdit(
            self._page,
            self._record.current,
            state,
            RenderSource(extract, 0),
            result,
        )

        return self.edit

    def clean(self) -> None:
        """Değişiklik hazırlanamadıysa ondan geriye bir şey kalmaz."""
        kept = self.edit and self.edit.source.path

        for path in self._paths:
            if path != kept:
                _discard(path)

        if self.edit is None:
            self._record.document.release(self.streams)

    def release(self) -> None:
        self._record.document.release(self.streams)


class PdfDocumentEditor:
    def __init__(
        self,
        document: WorkingDocument,
        restriction: DocumentRefusalReason | None = None,
    ) -> None:
        self._main = document
        self._restriction = restriction
        self._documents = [document]
        # Windows, geçici klasördeki açık dosyayı sildirmez; kapanışta kalan
        # dosya oturumun sonucunu bozmamalıdır.
        self._folder = TemporaryDirectory(
            prefix="pdf_reme_edit_", ignore_cleanup_errors=True
        )
        self._file_numbers = count()
        self._pages: dict[PageId, _Page] = {}
        # Her sayfanın yalnızca güncel kopyası saklanır.
        self._extracts: dict[PageId, _Extract] = {}
        self._retired: deque[Path] = deque()
        self._pending: _Attempt | None = None
        # Panodaki görsel, çıktığı değişiklik unutulsa da yapıştırılabilir.
        self._copies = WeakSet[CopiedImage]()
        # Numara yeniden kullanılmaz: eski seçim başka sayfaya denk gelmez.
        self._numbers = count(document.page_count)

        for number in self.source_order:
            self._add_file_page(
                number,
                document,
                restriction,
                PageOrigin(PageKind.ORIGINAL, number + 1),
            )

    @classmethod
    def open(cls, source: Path) -> Self:
        """Parolalı ve okunamayan belge DocumentRefusedError verir. İmzalı,
        onarım gerektiren veya çok büyük belgede yalnızca sayfa işlemleri
        yapılabilir; nedeni `text_restriction`'dadır."""
        return cls(*_open_document(source))

    def close(self) -> None:
        for document in self._documents:
            document.close()

        self._folder.cleanup()

    @property
    def source_order(self) -> tuple[PageId, ...]:
        return tuple(range(self._main.page_count))

    @property
    def text_restriction(self) -> DocumentRefusalReason | None:
        return self._restriction

    def page_reference(self, page: PageId) -> PageReference:
        return self._page(page).document.page_reference(page)

    def read_page(
        self, reference: PageReference, check_cancelled: CancelCheck
    ) -> PageContent:
        return read_page_content(
            self._page(reference.index).document,
            reference,
            check_cancelled=check_cancelled,
        )

    def describe(self, page: PageId) -> SessionPage:
        record = self._page(page)
        reference = record.document.page_reference(page)

        return SessionPage(
            id=page,
            origin=record.origin,
            reference=reference,
            geometry=read_page_geometry(record.document.page(reference)),
            is_changed=record.current is not record.initial,
            source=self._unchanged_source(record),
        )

    def render_source(self, page: PageId) -> RenderSource:
        record = self._page(page)
        record.document.ensure_source_unchanged()

        return self._unchanged_source(record) or RenderSource(
            self._current_extract(page).path, 0
        )

    @staticmethod
    def _unchanged_source(record: _Page) -> RenderSource | None:
        if not record.is_as_in_file:
            return None

        return RenderSource(record.document.source, record.base)

    def describe_text(
        self, content: PageContent, selected: Sequence[int]
    ) -> tuple[SelectedStyle, tuple[int, ...]]:
        document = self._page(content.page.index).document
        content.page.ensure_current(document.page_reference(content.page.index))

        return describe_text(
            document, content, [content.glyphs[index] for index in selected]
        )

    def prepare_text(
        self,
        content: PageContent,
        selected: Sequence[int],
        text: str,
        format: TextFormat,
        policy: FontPolicy,
        check_cancelled: CancelCheck,
    ) -> PreparedEdit:
        page = content.page.index
        record = self._text_page(page)
        document, before = record.document, record.current
        glyphs = [content.glyphs[position] for position in selected]

        if any(
            added_text_index(
                document.objects(content.page).contents,
                len(before.texts),
                glyph,
            )
            is not None
            for glyph in glyphs
        ):
            raise EditRefusedError(EditRefusalReason.ADDED_TEXT_SELECTED)

        old = self._current_extract(page).path

        with self._attempt(page) as attempt:
            written = write_text(
                document, content, glyphs, text, policy, check_cancelled, format
            )
            objects = document.objects(content.page)
            base = base_objects(objects, before.base, len(before.texts))
            new = attempt.extract(objects)
            check_text_edit(
                old,
                new,
                glyphs,
                text,
                policy,
                format,
                check_cancelled=check_cancelled,
            )

            if before.texts:
                # Eklenen metinler sonradan bu temelden yeniden yazılacak.
                check_added_texts(
                    attempt.extract(base),
                    new,
                    before.texts,
                    check_cancelled=check_cancelled,
                )

            return attempt.prepared(
                PdfPageState(objects, before.rotate, base, before.texts),
                new,
                EditResult(
                    page=content.page,
                    original_font=written.original_font,
                    substitute_fonts=written.substitute_fonts,
                    lost_italic=written.lost_italic,
                    old_width=written.old_width,
                    new_width=written.new_width,
                    moved_following_text=written.moved_following_text,
                ),
            )

    def prepare_added_texts(
        self,
        page: PageId,
        texts: Sequence[NewText],
        check_cancelled: CancelCheck,
    ) -> PreparedEdit:
        record = self._text_page(page)
        before = record.current

        with self._attempt(page) as attempt:
            objects = write_added_texts(
                record.document,
                before.base,
                texts,
                check_cancelled=check_cancelled,
            )
            new = attempt.extract(objects)

            if texts:
                check_added_texts(
                    attempt.extract(before.base),
                    new,
                    texts,
                    check_cancelled=check_cancelled,
                )

            return attempt.prepared(
                PdfPageState(objects, before.rotate, before.base, tuple(texts)),
                new,
            )

    def images(
        self, content: PageContent, check_cancelled: CancelCheck
    ) -> tuple[PageImage, ...]:
        return page_images(
            self._page(content.page.index).document, content, check_cancelled
        )

    def describe_image(
        self, content: PageContent, index: int, check_cancelled: CancelCheck
    ) -> ImageDescription:
        return describe_image(
            self._page(content.page.index).document,
            content,
            index,
            check_cancelled,
        )

    def load_image(self, source: Path | bytes | Picture) -> NewImage:
        return load_image(source)

    def copy_image(
        self, content: PageContent, index: int, check_cancelled: CancelCheck
    ) -> NewImage:
        image = copy_image(
            self._page(content.page.index).document,
            content,
            index,
            check_cancelled,
        )
        self._copies.add(image.payload)

        return image

    def visible_image(
        self, content: PageContent, index: int, check_cancelled: CancelCheck
    ) -> Picture:
        pixels = image_pixels(
            self._page(content.page.index).document,
            content,
            index,
            ExportMode.VISIBLE,
            check_cancelled,
            can_shrink=True,
        )

        return as_picture(pixels)

    def export_image(
        self,
        content: PageContent,
        index: int,
        mode: ExportMode,
        target: Path,
        check_cancelled: CancelCheck,
    ) -> frozenset[ExportLoss]:
        document = self._page(content.page.index).document
        publisher = OutputPublisher()
        publisher.ensure_absent(target)
        candidate = self._new_path()

        try:
            losses = write_image(
                document,
                content,
                index,
                mode,
                target.suffix.lower(),
                candidate,
                check_cancelled,
            )
            check_cancelled()
            publisher.publish(candidate, target, sha256=_digest(candidate))

            return losses
        finally:
            _discard(candidate)

    def prepare_image(
        self,
        content: PageContent,
        index: int,
        change: ImageChange | None,
        allows_covering: bool,
        check_cancelled: CancelCheck,
    ) -> PreparedEdit:
        document = self._text_page(content.page.index).document
        ensure_change_allowed(document, content, index, change, check_cancelled)

        def write(base: PageContent) -> ExpectedImage | None:
            image = base.images[index]

            if change is None:
                delete_image(document, base, image)
                return None

            expected = stored_image(
                document, change.replacement, change.placement
            )
            change_image(
                document,
                base,
                image,
                expected.placement,
                expected.data,
                check_cancelled,
            )

            return expected

        return self._prepared_image(
            content.page, index, write, allows_covering, check_cancelled
        )

    def prepare_new_image(
        self,
        page: PageId,
        image: NewImage,
        placement: ImagePlacement,
        allows_covering: bool,
        check_cancelled: CancelCheck,
    ) -> PreparedEdit:
        document = self._text_page(page).document
        reference = document.page_reference(page)
        ensure_visible_size(placement)

        def write(_: PageContent) -> ExpectedImage:
            expected = stored_image(document, image, placement)
            document.put(
                page,
                insert_image(
                    document,
                    document.objects(reference),
                    expected.data,
                    expected.placement,
                    expected.color,
                    check_cancelled,
                ),
            )

            return expected

        return self._prepared_image(
            reference, None, write, allows_covering, check_cancelled
        )

    def _prepared_image(
        self,
        reference: PageReference,
        index: int | None,
        write: Callable[[PageContent], ExpectedImage | None],
        allows_covering: bool,
        check_cancelled: CancelCheck,
    ) -> PreparedEdit:
        """Görsel, eklenen metinlerin altındaki içerikte değişir; metinler
        sonra yeniden yazılır."""
        page = reference.index
        record = self._pages[page]
        document, before = record.document, record.current
        current = self._current_extract(page).path

        with self._attempt(page) as attempt:
            old = attempt.extract(before.base) if before.texts else current
            expected = write(
                read_page_content(
                    document, reference, check_cancelled=check_cancelled
                )
            )
            base = objects = document.objects(reference)
            new = extract = attempt.extract(base)
            check_image_edit(
                old,
                new,
                index,
                expected,
                allows_covering=allows_covering,
                check_cancelled=check_cancelled,
            )

            if before.texts:
                objects = write_added_texts(
                    document,
                    base,
                    before.texts,
                    check_cancelled=check_cancelled,
                )
                extract = attempt.extract(objects)
                check_added_texts(
                    new,
                    extract,
                    before.texts,
                    check_cancelled=check_cancelled,
                )

            return attempt.prepared(
                PdfPageState(objects, before.rotate, base, before.texts),
                extract,
            )

    def commit(self, edit: PreparedEdit) -> PageReference:
        attempt = self._pending

        if attempt is None or attempt.edit is not edit:
            raise StaleReferenceError("Değişiklik artık hazır değil.")

        self._page(edit.page).document.ensure_source_unchanged()
        self._pending = None
        extract = self._extracts.get(edit.page)
        self._apply(edit.page, edit.after)
        self._extracts[edit.page] = _Extract(edit.after, edit.source.path)

        if extract is not None:
            self._retire(extract.path)

        return self.page_reference(edit.page)

    def added_texts(self, page: PageId) -> tuple[PlacedText, ...]:
        return tuple(map(self.measure, self._page(page).current.texts))

    def measure(self, text: NewText) -> PlacedText:
        layout = measure_new_text(text)

        return PlacedText(text, layout.box, layout.fonts, layout.lost_italic)

    def rotate(
        self, pages: Sequence[PageId], degrees: int
    ) -> tuple[PageChange, ...]:
        changes = []

        for number in pages:
            record = self._page(number)
            record.document.ensure_source_unchanged()
            changes.append(
                PageChange(number, record.current, _rotated(record, degrees))
            )

        # Haller hazır olmadan hiçbir sayfaya dokunulmaz.
        for change in changes:
            self._apply(change.page, change.after)

        return tuple(changes)

    def duplicate(self, pages: Sequence[PageId]) -> tuple[PageId, ...]:
        records = [self._page(number) for number in pages]

        for record in records:
            record.document.ensure_source_unchanged()

        copies = []

        for number, record in zip(pages, records, strict=True):
            copy = next(self._numbers)
            record.document.copy_page(number, copy)
            state = replace(record.current, digest=None)
            self._pages[copy] = _Page(
                record.document,
                record.base,
                PageOrigin(PageKind.DUPLICATE, record.origin.source_page),
                record.restriction,
                record.baseline,
                state,
                state,
            )
            copies.append(copy)

        return tuple(copies)

    def add_blank(self, neighbour: PageId) -> PageId:
        record = self._page(neighbour)
        self._main.ensure_source_unchanged()
        size = blank_page_like(record.document.page_object(neighbour))
        number = next(self._numbers)
        self._main.add_blank_page(number, size.width, size.height)
        state = _read_state(self._main, number)
        self._pages[number] = _Page(
            self._main,
            None,
            PageOrigin(PageKind.BLANK),
            self._restriction,
            state,
            state,
            state,
        )

        return number

    def insert(
        self,
        source: Path,
        indexes: Sequence[int],
        check_cancelled: CancelCheck,
    ) -> tuple[PageId, ...]:
        wanted = tuple(dict.fromkeys(indexes))

        if not wanted:
            raise PageEditError(PageEditReason.NO_PAGES)

        check_cancelled()
        document, restriction = _open_inserted(source)

        try:
            check_cancelled()

            if not all(0 <= index < document.page_count for index in wanted):
                raise PageEditError(PageEditReason.SOURCE_PAGE)

            numbers = {next(self._numbers): index for index in wanted}
            document.renumber(numbers)
            document.share_budget(self._main)

            for number, index in numbers.items():
                self._add_file_page(
                    number,
                    document,
                    restriction,
                    PageOrigin(PageKind.INSERTED, index + 1, source.name),
                    base=index,
                )
        except BaseException:
            document.close()
            raise

        self._documents.append(document)

        return tuple(numbers)

    def restore(self, states: Mapping[PageId, PdfPageState]) -> None:
        for number in states:
            self._page(number).document.ensure_source_unchanged()

        for number, state in states.items():
            self._apply(number, state)

    def release_unused(
        self, changes: Iterable[PageChange], pages: Collection[PageId]
    ) -> None:
        for document, numbers in self._used(changes, pages).items():
            document.release_unused(numbers)

        for number, record in self._pages.items():
            if (
                not self._is_reachable(number, pages)
                and record.current is not record.baseline
            ):
                # Bir daha gösterilmeyecek sayfa son halini tutmaz.
                record.initial = record.baseline
                self._apply(number, record.baseline)

    @contextmanager
    def sparing_unused(
        self, changes: Iterable[PageChange], pages: Collection[PageId]
    ) -> Iterator[None]:
        with ExitStack() as stack:
            for document, numbers in self._used(changes, pages).items():
                stack.enter_context(document.sparing_unused(numbers))

            yield

    def _is_reachable(self, page: PageId, pages: Collection[PageId]) -> bool:
        """Kaynağın sayfaları silinse de bütün değişiklikler atılınca geri
        gelir."""
        return page in pages or page < len(self.source_order)

    def _used(
        self, changes: Iterable[PageChange], pages: Collection[PageId]
    ) -> dict[WorkingDocument, set[ObjectNumber]]:
        used = {document: set() for document in self._documents}

        for change in changes:
            for state in (change.before, change.after):
                self._use(used, change.page, state)

        for number, record in self._pages.items():
            self._use(used, number, record.baseline)

            if self._is_reachable(number, pages):
                self._use(used, number, record.initial)
                self._use(used, number, record.current)

        if self._pending is not None:
            edit = self._pending.edit
            self._use(used, edit.page, edit.after)

        for copy in self._copies:
            if not copy.owner.is_closed:
                used[copy.owner].update(copy.owner.new_objects(copy.stream))

        return used

    def _use(
        self,
        used: Mapping[WorkingDocument, set[ObjectNumber]],
        page: PageId,
        state: PdfPageState,
    ) -> None:
        document = self._pages[page].document

        if state.added is None:
            state.added = document.new_objects(
                state.objects.contents,
                state.objects.resources,
                state.base.contents,
                state.base.resources,
            )

        used[document].update(state.added)

    def restore_all(self) -> None:
        self._drop_pending()
        originals = self.source_order
        self.restore(
            {
                number: self._pages[number].initial
                for number in originals
                if self._pages[number].current
                is not self._pages[number].initial
            }
        )

        for number in [page for page in self._pages if page >= len(originals)]:
            record = self._pages.pop(number)

            if record.document is self._main:
                self._main.forget_page(number)

            extract = self._extracts.pop(number, None)

            if extract is not None:
                self._retire(extract.path)

        for document in self._documents[1:]:
            document.close()

        del self._documents[1:]

    def save(
        self,
        target: Path,
        order: Sequence[PageId],
        check_cancelled: CancelCheck,
    ) -> None:
        records = [self._page(number) for number in order]
        documents = list(
            dict.fromkeys(
                [self._main, *(record.document for record in records)]
            )
        )
        _ensure_unchanged(documents)

        publisher = OutputPublisher()
        publisher.ensure_absent(target)
        candidate = self._new_path()

        try:
            if self._restriction is None and not self._has_page_changes(order):
                digest = self._write_edited(candidate, check_cancelled)
            else:
                digest = self._write_assembled(
                    candidate, order, documents, check_cancelled
                )

            _ensure_unchanged(documents)
            check_cancelled()
            # Denetlenen baytlardan başkası yayımlanmaz.
            publisher.publish(candidate, target, sha256=digest)
        finally:
            _discard(candidate)

    def _write_edited(
        self, candidate: Path, check_cancelled: CancelCheck
    ) -> bytes:
        """Sayfalar yerinde: belge olduğu gibi yazılır."""
        self._main.pdf.save(candidate, fix_metadata_version=False)
        check_cancelled()
        digest = _digest(candidate)
        check_saved_output(
            self._main.source,
            candidate,
            {
                number: VerifiedPage(self._current_extract(number).path)
                for number in self.source_order
                if self._pages[number].current
                is not self._pages[number].initial
            },
            check_cancelled=check_cancelled,
        )

        return digest

    def _write_assembled(
        self,
        candidate: Path,
        order: Sequence[PageId],
        documents: Sequence[WorkingDocument],
        check_cancelled: CancelCheck,
    ) -> bytes:
        """Belge sıradaki sayfalardan yeniden kurulur."""
        records = [self._pages[number] for number in order]
        parts = [
            _part(number, record)
            for number, record in zip(order, records, strict=True)
        ]
        check_cancelled()

        with assemble(parts) as pdf:
            for record, page in zip(records, pdf.pages, strict=True):
                if record.origin.kind in _DETACHED:
                    _reflect(pdf, record.current, page.obj)

            save_assembled(pdf, parts, candidate)

        check_cancelled()
        digest = _digest(candidate)
        check_assembled_output(
            [document.source for document in documents],
            candidate,
            [
                SessionPageCheck(
                    record.document.page_object(number),
                    record.document,
                    VerifiedPage(self._current_extract(number).path)
                    if record.has_new_content
                    else None,
                )
                for number, record in zip(order, records, strict=True)
            ],
            self._removed_contents(order),
            pages_may_repeat=any(
                record.origin.kind is PageKind.DUPLICATE for record in records
            ),
            check_cancelled=check_cancelled,
        )

        return digest

    def _has_page_changes(self, order: Sequence[PageId]) -> bool:
        return tuple(order) != self.source_order or any(
            _angle(self._pages[number].current.rotate)
            != _angle(self._pages[number].initial.rotate)
            for number in order
        )

    def _removed_contents(self, order: Sequence[PageId]) -> list[Object]:
        kept = set(order)

        return [
            state.objects.contents
            for number, record in self._pages.items()
            if number not in kept
            for state in (record.initial, record.current)
            if state.objects.contents is not None
        ]

    def _add_file_page(
        self,
        number: PageId,
        document: WorkingDocument,
        restriction: DocumentRefusalReason | None,
        origin: PageOrigin,
        *,
        base: int | None = None,
    ) -> None:
        state = _read_state(document, number)
        self._pages[number] = _Page(
            document,
            number if base is None else base,
            origin,
            restriction,
            state,
            state,
            state,
        )

    @contextmanager
    def _attempt(self, page: PageId) -> Iterator[_Attempt]:
        """Sayfa, çıkışta her durumda önceki halindedir."""
        self._drop_pending()
        record = self._page(page)
        document, objects = record.document, record.current.objects
        document.ensure_source_unchanged()
        attempt = _Attempt(page, record, Path(self._folder.name))

        try:
            with document.recording() as attempt.streams:
                yield attempt
        finally:
            document.put(page, objects)
            attempt.clean()

        self._pending = attempt

    def _drop_pending(self) -> None:
        if self._pending is not None:
            self._pending.release()
            self._retire(self._pending.edit.source.path)
            self._pending = None

    def _text_page(self, number: PageId) -> _Page:
        record = self._page(number)

        if record.restriction is not None:
            raise DocumentRefusedError(record.restriction)

        return record

    def _page(self, number: PageId) -> _Page:
        if number not in self._pages:
            raise IndexError(f"Sayfa yok: {number}")

        return self._pages[number]

    def _apply(self, number: PageId, state: PdfPageState) -> None:
        record = self._pages[number]
        record.document.put(number, state.objects)
        record.document.put_rotation(number, state.rotate)
        record.current = state
        record.document.commit(number)

    def _extract(self, number: PageId, target: Path) -> None:
        document = self._pages[number].document
        extract_page_object(
            document.pdf, document.page_object(number).obj, target
        )

    def _current_extract(self, number: PageId) -> _Extract:
        state = self._pages[number].current
        extract = self._extracts.get(number)

        if extract is not None and extract.state is state:
            return extract

        path = self._new_path()
        self._extract(number, path)
        digest = _digest(path)

        if state.digest is None:
            state.digest = digest
        elif state.digest != digest:
            _discard(path)
            raise EditRefusedError(EditRefusalReason.DOCUMENT_CHANGED)

        if extract is not None:
            self._retire(extract.path)

        self._extracts[number] = extract = _Extract(state, path)

        return extract

    def _retire(self, path: Path) -> None:
        self._retired.append(path)

        if len(self._retired) > _RETIRED_EXTRACTS:
            _discard(self._retired.popleft())

    def _new_path(self) -> Path:
        return Path(self._folder.name) / f"{next(self._file_numbers)}.pdf"


def open_session(source: Path) -> EditingSession:
    """Düzenleme oturumunun tek kurulduğu yer."""
    return EditingSession(PdfDocumentEditor.open(source))


def _open_document(
    source: Path,
) -> tuple[WorkingDocument, DocumentRefusalReason | None]:
    """Belge ve metnini değiştirmeye engel olan neden."""
    document, restriction = _open_editable(source)

    if not is_drawable(source):
        document.close()
        raise DocumentRefusedError(DocumentRefusalReason.UNDRAWABLE)

    return document, restriction


def _open_editable(
    source: Path,
) -> tuple[WorkingDocument, DocumentRefusalReason | None]:
    try:
        document = WorkingDocument.open(
            source, allow_encrypted=False, allow_signed=False
        )
    except DocumentRefusedError as refusal:
        if refusal.reason not in _PAGES_ONLY:
            raise

        try:
            return WorkingDocument.open_for_pages(source), refusal.reason
        except (DocumentRefusedError, pikepdf.PdfError) as error:
            raise refusal from error

    return document, None


def _open_inserted(
    source: Path,
) -> tuple[WorkingDocument, DocumentRefusalReason | None]:
    try:
        return _open_document(source)
    except DocumentRefusedError as error:
        raise PageEditError(
            PageEditReason.SOURCE_ENCRYPTED
            if error.reason is DocumentRefusalReason.ENCRYPTED
            else PageEditReason.SOURCE_UNREADABLE
        ) from error
    except (OSError, ValueError) as error:
        raise PageEditError(PageEditReason.SOURCE_UNREADABLE) from error


def _read_state(document: WorkingDocument, number: PageId) -> PdfPageState:
    objects = document.objects(document.page_reference(number))

    return PdfPageState(objects, document.rotation_entry(number), objects)


def _angle(rotate: Object | int | None) -> int:
    """Görüntüleyiciler gibi: sayı olmayan açı yok sayılır, ara açı çeyrek
    dönüşe iner."""
    try:
        angle = int(rotate or 0)
    except TypeError:
        return 0

    return angle // _QUARTER_TURN * _QUARTER_TURN % _FULL_TURN


def _rotated(record: _Page, degrees: int) -> PdfPageState:
    """İlk açısına dönen sayfanın /Rotate girdisi de ilk halindeki gibidir."""
    current = record.current
    angle = (_angle(current.rotate) + degrees) % _FULL_TURN

    if angle != _angle(record.initial.rotate):
        return replace(current, rotate=angle, digest=None)

    if current.objects is record.initial.objects:
        return record.initial

    return replace(current, rotate=record.initial.rotate, digest=None)


def _part(number: PageId, record: _Page) -> SourcePage | BlankPage:
    if record.base is None:
        box = record.document.page_object(number).mediabox
        left, bottom, right, top = (float(value) for value in box)

        return BlankPage(right - left, top - bottom)

    return SourcePage(
        record.document.pdf,
        record.base,
        is_primary=record.origin.kind is not PageKind.DUPLICATE,
    )


def _reflect(pdf: pikepdf.Pdf, state: PdfPageState, page: Object) -> None:
    """Ağaçta olmayan sayfanın yerine aslı veya boş sayfa alınmıştır; kendi
    halini üzerine yazar."""
    for key, value in (
        ("/Contents", state.objects.contents),
        ("/Resources", state.objects.resources),
        ("/Rotate", state.rotate),
    ):
        if value is not None:
            page[key] = imported(pdf, value)
        elif key in page:
            del page[key]


def _ensure_unchanged(documents: Sequence[WorkingDocument]) -> None:
    for document in documents:
        document.ensure_source_unchanged()


def _digest(path: Path) -> bytes:
    with path.open("rb") as stream:
        return file_digest(stream, _DIGEST).digest()


def _discard(path: Path) -> None:
    # Kilitli dosya klasörle birlikte silinir.
    with suppress(OSError):
        path.unlink(missing_ok=True)
