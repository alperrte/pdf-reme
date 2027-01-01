"""Değişen komutların sayfaya veya yalnızca seçilen form kullanımına
yazılması."""

from collections.abc import Collection, Iterator, Mapping, Sequence

from pikepdf import Array, Dictionary, Object, Stream

from pdf_reme.domain.document.occurrences import FormOccurrence
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.source import (
    ContentSpan,
    FormPath,
    ResourceCategory,
    ResourceReference,
)
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.content.stream_decoder import decode_stream
from pdf_reme.infrastructure.pdf.editing.content_patch import (
    Patch,
    patched_streams,
)
from pdf_reme.infrastructure.pdf.editing.fill_color import fill_operators
from pdf_reme.infrastructure.pdf.editing.unused_objects import unused_objects
from pdf_reme.infrastructure.pdf.editing.working_document import (
    PageObjects,
    WorkingDocument,
)

_RESOURCES = "/Resources"
_DRAW = b"Do"
# Kopyalanan akışın sıkıştırması kendisine aittir.
_ENCODING_KEYS = ("/Length", "/Filter", "/DecodeParms", "/DL")
_CONTENT_LIMIT = ContentLimits().content_bytes

Additions = Mapping[ResourceCategory, Mapping[str, Object]]


class ContentScope:
    """Bir komutun bulunduğu içerik: sayfa veya bir formun tek kullanımı."""

    def __init__(
        self, document: WorkingDocument, content: PageContent, path: FormPath
    ) -> None:
        self._document = document
        self._content = content
        self._path = path
        self._forms: dict[FormPath, FormOccurrence] = {
            form.content_path: form for form in content.forms
        }
        self._objects = document.objects(content.page)
        self.resources, self._owner = self._resources_of(path)
        self._streams = [decoded_stream(stream) for stream in self._stream_objects()]

    @property
    def streams(self) -> ContentStreams:
        return ContentStreams(self._streams)

    def source_bytes(self, span: ContentSpan) -> tuple[bytes, ...]:
        """Komutun özgün baytları; geçtiği her akış için bir parça."""
        return self.streams.pieces(span)

    def find(self, reference: ResourceReference) -> Object | None:
        """Kaynak bu içerikte adıyla kullanılabiliyorsa kendisi. Üst içerikten
        miras kalan font formun kendi sözlüğünde yoktur."""
        if reference.form_path != self._owner:
            return None

        entries = self.resources.get(reference.category.value)

        return (
            entries.get(reference.name)
            if isinstance(entries, Dictionary)
            else None
        )

    def new_names(
        self, category: ResourceCategory, prefix: str
    ) -> Iterator[str]:
        """Sözlükte bulunmayan adlar, sırayla."""
        return free_names(
            self.resources, category, prefix, self._document.retired_names
        )

    def fill_operators(
        self, instruction: int, budget: ContentBudget
    ) -> tuple[bytes, ...] | None:
        """`instruction` komutunun yerindeki dolgu rengini yeniden kuran
        komutlar; kurulamıyorsa None."""
        levels = []

        for depth in range(len(self._path)):
            outer = ContentScope(
                self._document, self._content, self._path[:depth]
            )
            drawn = self._forms[self._path[: depth + 1]].source.instruction
            levels.append((outer.streams, drawn))

        levels.append((self.streams, instruction))

        return fill_operators(levels, budget)

    def write(self, patches: Sequence[Patch], additions: Additions) -> None:
        """İçteki form kopyalanır ve onu çizen `Do` kopyayı gösterir; bu,
        sayfanın kendi içeriğine kadar yinelenir. Formun, akışların ve kaynak
        sözlüğünün öbür kullanımları değişmez. Düzenlemeyle çizilmez olan
        görsel ve formlar yeni sözlüğe alınmaz."""
        path = self._path

        while path:
            form = self._forms[path]
            copy = self._copied_form(path, patches, additions)
            path = path[:-1]
            name = next(
                free_names(
                    self._resources_of(path)[0],
                    ResourceCategory.XOBJECT,
                    "Fm",
                    self._document.retired_names,
                )
            )
            patches = [Patch(form.source.span, b" %s Do " % name.encode())]
            additions = {ResourceCategory.XOBJECT: {name: copy}}

        contents = self._objects.contents
        streams = self._page_contents(patches)
        self._document.put(
            self._content.page.index,
            PageObjects(
                streams,
                self._edited_resources(
                    self._resources_of(())[0],
                    additions,
                    patches,
                    _content_streams(contents),
                    _content_streams(streams),
                ),
            ),
        )

    def _resources_of(self, path: FormPath) -> tuple[Dictionary, FormPath]:
        """Geçerli sözlük ve sahibi. Kendi sözlüğü olmayan form, çizildiği
        içeriğinkini kullanır."""
        while path:
            form = self._form(path)

            if _RESOURCES in form:
                return dictionary(form.get(_RESOURCES)), path

            path = path[:-1]

        return dictionary(self._objects.resources), ()

    def _stream_objects(self) -> list[Object]:
        return (
            [self._form(self._path)]
            if self._path
            else _elements(self._objects.contents)
        )

    def _form(self, path: FormPath) -> Stream:
        return self._document.resource(self._forms[path].resource)

    def _copied_form(
        self, path: FormPath, patches: Sequence[Patch], additions: Additions
    ) -> Stream:
        form = self._form(path)
        old = decoded_stream(form)
        (data,) = patched_streams([old], patches)
        copy = self._document.new_stream(data)

        for key, value in form.stream_dict.items():
            if key not in _ENCODING_KEYS:
                copy.stream_dict[key] = value

        copy.stream_dict[_RESOURCES] = self._edited_resources(
            self._resources_of(path)[0],
            additions,
            patches,
            ContentStreams([old]),
            ContentStreams([data]),
        )

        return copy

    def _edited_resources(
        self,
        resources: Dictionary,
        additions: Additions,
        patches: Sequence[Patch],
        old: ContentStreams,
        new: ContentStreams,
    ) -> Dictionary:
        """Değişen içeriğin kendi sözlüğü."""
        result = extended(resources, additions)

        if not any(
            _DRAW in piece
            for patch in patches
            for piece in old.pieces(patch.span)
        ):
            return result

        unused = self._unused(resources, new)

        # Baştan beri kullanılmayan ad düzenlemenin konusu değildir.
        if unused and (dropped := unused - self._unused(resources, old)):
            key = ResourceCategory.XOBJECT.value
            result[key] = Dictionary(
                {
                    name: item
                    for name, item in result[key].items()
                    if name not in dropped
                }
            )
            self._document.retired_names |= dropped

        return result

    def _unused(
        self, resources: Dictionary, streams: ContentStreams
    ) -> frozenset[str]:
        page = self._document.page(self._content.page).obj

        return unused_objects(
            resources, streams, page.get("/Annots"), _keep_going
        )

    def _page_contents(self, patches: Sequence[Patch]) -> Object:
        contents = self._objects.contents
        old = _elements(contents)
        parts = patched_streams([decoded_stream(stream) for stream in old], patches)
        streams = [
            stream if data is None else self._document.new_stream(data)
            for stream, data in zip(old, parts, strict=True)
        ]

        return Array(streams) if isinstance(contents, Array) else streams[0]


def decoded_stream(stream: Object | None) -> bytes:
    """Okuyucu gibi: akış olmayan eleman boş sayılır, sırası korunur."""
    if not isinstance(stream, Stream):
        return b""

    return decode_stream(stream, _CONTENT_LIMIT).data


def dictionary(value: Object | None) -> Dictionary:
    return value if isinstance(value, Dictionary) else Dictionary()


def _elements(contents: Object | None) -> list[Object | None]:
    return list(contents) if isinstance(contents, Array) else [contents]


def _content_streams(contents: Object | None) -> ContentStreams:
    return ContentStreams(
        [decoded_stream(stream) for stream in _elements(contents)]
    )


def _keep_going() -> None:
    """Aynı içerik az önce okundu; kısa süren ikinci okuma kesilmez."""


def extended(resources: Dictionary, additions: Additions) -> Dictionary:
    """Yalnızca yeni ad eklenmiş kopya; eski girdiler aynı nesnelerdir."""
    result = Dictionary(dict(resources.items()))

    for category, items in additions.items():
        if items:
            key = category.value
            result[key] = Dictionary(
                {**dict(dictionary(resources.get(key)).items()), **items}
            )

    return result


def free_names(
    resources: Dictionary,
    category: ResourceCategory,
    prefix: str,
    retired: Collection[str] = (),
) -> Iterator[str]:
    used = {*dictionary(resources.get(category.value)).keys(), *retired}
    number = 0

    while True:
        number += 1
        name = f"/{prefix}{number}"

        if name not in used:
            yield name
