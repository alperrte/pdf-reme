"""Bir sayfa okunurken toplananlar ve sayfa boyunca paylaşılan nesneler."""

from collections.abc import Hashable
from functools import cached_property

from pikepdf import Object

from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.occurrences import (
    FormOccurrence,
    ImageOccurrence,
)
from pdf_reme.domain.document.page_content import (
    ContentIssue,
    ContentIssueKind,
    PageContent,
    UnresolvedText,
)
from pdf_reme.domain.document.page_geometry import PageGeometry
from pdf_reme.domain.document.source import PageReference, SourceReference
from pdf_reme.domain.document.text import Glyph, TextStyle
from pdf_reme.infrastructure.pdf.content.budget import ContentBudget
from pdf_reme.infrastructure.pdf.content.optional_content import (
    OptionalContent,
)
from pdf_reme.infrastructure.pdf.content.stream_decoder import (
    DecodedStream,
    decode_stream,
)
from pdf_reme.infrastructure.pdf.content.structure_tree import StructureTree
from pdf_reme.infrastructure.pdf.content.text_object import SharedPoints
from pdf_reme.infrastructure.pdf.fonts.font_reader import Font, read_font

# Boş akışın da okunma maliyeti vardır; çok sayıda boş akış sınırsız
# olmamalıdır.
_STREAM_COST = 256


class PageCollector:
    def __init__(
        self, page: PageReference, budget: ContentBudget, catalog: Object
    ) -> None:
        self.page = page
        self.budget = budget
        self.points = SharedPoints()
        self._catalog = catalog
        self._glyphs: list[Glyph] = []
        self._unresolved_text: list[UnresolvedText] = []
        self._images: list[ImageOccurrence] = []
        self._forms: list[FormOccurrence] = []
        self._issues: dict[
            ContentIssueKind, tuple[SourceReference | None, int]
        ] = {}
        self._styles: dict[TextStyle, TextStyle] = {}
        self._fonts: dict[Hashable, Font | EditabilityReason] = {}
        self._streams: dict[tuple[int, int], DecodedStream] = {}

    # Belge geneli bilgiler yalnızca sayfada gerekince okunur.

    @cached_property
    def structure(self) -> StructureTree:
        return StructureTree(self._catalog, self.budget)

    @cached_property
    def layers(self) -> OptionalContent:
        return OptionalContent(self._catalog, self.budget)

    def add_glyphs(self, glyphs: list[Glyph]) -> None:
        """Harfler, yerleştirilirken bütçeden düşülmüştür."""
        self._glyphs += glyphs

    def add_unresolved_text(self, text: UnresolvedText) -> None:
        self.budget.spend("objects")
        self._unresolved_text.append(text)

    def add_image(self, image: ImageOccurrence) -> None:
        self.budget.spend("objects")
        self._images.append(image)

    def add_form(self, form: FormOccurrence) -> None:
        self.budget.spend("forms")
        self._forms.append(form)

    def report(
        self, kind: ContentIssueKind, source: SourceReference | None = None
    ) -> None:
        first, count = self._issues.get(kind, (source, 0))
        self._issues[kind] = first, count + 1

    def shared_style(self, style: TextStyle) -> TextStyle:
        """Eşit stiller tek nesnedir; harf başına kopya tutulmaz."""
        return self._styles.setdefault(style, style)

    def font(self, key: Hashable, value: Object) -> Font | EditabilityReason:
        if key not in self._fonts:
            self._fonts[key] = read_font(value, self.budget)

        return self._fonts[key]

    def decoded(self, stream: Object) -> DecodedStream:
        """Yeniden kullanılan akış bir kez açılır ama her kullanımı sayılır:
        içeriği her seferinde yeniden okunacaktır."""
        decoded = self._streams.get(stream.objgen)

        if decoded is None:
            decoded = decode_stream(
                stream, self.budget.remaining("content_bytes")
            )
            self._streams[stream.objgen] = decoded

        self.budget.spend("content_bytes", len(decoded.data) + _STREAM_COST)

        return decoded

    def content(self, geometry: PageGeometry) -> PageContent:
        return PageContent(
            page=self.page,
            geometry=geometry,
            glyphs=tuple(self._glyphs),
            unresolved_text=tuple(self._unresolved_text),
            images=tuple(self._images),
            forms=tuple(self._forms),
            issues=tuple(
                ContentIssue(kind, source, count)
                for kind, (source, count) in self._issues.items()
            ),
        )
