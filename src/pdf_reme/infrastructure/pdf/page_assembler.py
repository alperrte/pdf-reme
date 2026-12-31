import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property
from itertools import count
from pathlib import Path

import pikepdf
from pikepdf import Array, Dictionary, Name, Object, OutlineItem, Page, Pdf

from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.staged_output import staged_output

logger = logging.getLogger(__name__)

_LAYER_LISTS = (Name.OFF, Name.Order, Name.RBGroups, Name.Locked)
# Bozuk belgede iç içe geçmiş alan ağacına karşı sınır.
_MAX_FIELD_DEPTH = 50
_RESOURCE_NAME = re.compile(rb"/([^\s/\[\]()<>{}%]+)")


@dataclass(frozen=True)
class SourcePage:
    pdf: Pdf
    index: int
    rotation: int = 0
    # Aynı sayfa birkaç kez alınırsa bağlantı ve yer imleri buna gider;
    # hiçbiri işaretli değilse ilkine.
    is_primary: bool = False


@dataclass(frozen=True)
class BlankPage:
    width: float
    height: float


def blank_page_like(page: Page) -> BlankPage:
    """Sayfanın görünen boyutunda ve yönünde boş sayfa."""
    left, bottom, right, top = (float(value) for value in page.cropbox)
    width, height = abs(right - left), abs(top - bottom)

    if int(page.obj.get(Name.Rotate, 0)) % 180:
        width, height = height, width

    return BlankPage(width, height)


def write_pages(parts: Sequence[SourcePage | BlankPage], target: Path) -> Path:
    with staged_output(target) as candidate, assemble(parts) as pdf:
        save_assembled(pdf, parts, candidate)

    return target


def save_assembled(
    pdf: Pdf, parts: Sequence[SourcePage | BlankPage], path: Path
) -> None:
    """`assemble` sonucunu, kaynakların en yeni sürümünden eski olmayacak
    şekilde yazar."""
    versions = [
        part.pdf.pdf_version for part in parts if isinstance(part, SourcePage)
    ]
    pdf.save(
        path,
        min_version=max(versions, default=""),
        object_stream_mode=pikepdf.ObjectStreamMode.generate,
    )


def assemble(parts: Sequence[SourcePage | BlankPage]) -> Pdf:
    """Verilen sayfalardan yeni bir PDF kurar.

    Yer imleri, bağlantılar, form alanları ve katmanlar korunur.
    Seçilmeyen sayfaların içeriği ve form verisi çıktıya girmez. İmzalar
    değişen belgede geçersiz olacağı için kaldırılır, görünümleri kalır.
    Dönen PDF kaydedilene kadar kaynaklar açık kalmalıdır.
    """
    target = Pdf.new()
    sources: dict[int, _SourceCopy] = {}
    added: list[tuple[_SourceCopy, int, Page]] = []

    for part in parts:
        if isinstance(part, BlankPage):
            target.add_blank_page(page_size=(part.width, part.height))
            continue

        source = sources.setdefault(
            id(part.pdf), _SourceCopy(part.pdf, target)
        )
        page = source.add_page(part.index, part.is_primary)
        added.append((source, part.index, page))

        if part.rotation:
            page.rotate(part.rotation, relative=True)

    for source in sources.values():
        source.relink_annotations()
        source.copy_fields()
        source.copy_layers()
        source.copy_outline()

    for source, index, page in added:
        first = source.primary(index)

        if page.obj.objgen != first.obj.objgen and Name.Annots in first.obj:
            target.acroform.fix_copied_annotations(
                page, first, target.acroform
            )

    target.acroform.disable_digital_signatures()

    if len(sources) == 1:
        next(iter(sources.values())).copy_document_properties()

    return target


class _SourceCopy:
    """Bir kaynağın hedefe alınan sayfaları ve onlara bağlı yapılar."""

    def __init__(self, source: Pdf, target: Pdf) -> None:
        self._source = source
        self._target = target
        # Kaynak sayfa sırası -> hedefteki asıl kopyası
        self._pages: dict[int, Page] = {}
        self._destinations = _Destinations(source)

    def add_page(self, index: int, is_primary: bool) -> Page:
        self._target.pages.append(self._source.pages[index])
        page = self._target.pages[-1]

        # Etiket ağacı ve makale akışı taşınmaz; onlara işaret kalmasın.
        for key in (Name.StructParents, Name.B):
            if key in page.obj:
                del page.obj[key]

        if is_primary:
            self._pages[index] = page
        else:
            self._pages.setdefault(index, page)

        return page

    def primary(self, index: int) -> Page:
        return self._pages[index]

    def relink_annotations(self) -> None:
        """Bağlantıları çıktının sayfalarına bağlar.

        Adlı hedefler sayfaya çevrilir: iki belgede aynı ad varsa bağlantı
        öteki belgeye gitmesin.
        """
        for index, page in self._pages.items():
            annotations = _array(page.obj.get(Name.Annots))
            originals = _array(
                self._source.pages[index].obj.get(Name.Annots)
            )

            for annotation, original in zip(annotations, originals):
                if not isinstance(annotation, Dictionary):
                    continue

                annotation[Name.P] = page.obj

                if Name.StructParent in annotation:
                    del annotation[Name.StructParent]

                destination = self._destinations.of(original)

                if destination is None:
                    continue

                for key in (Name.Dest, Name.A):
                    if key in annotation:
                        del annotation[key]

                copied = self._copied_destination(destination)

                if copied is not None:
                    annotation[Name.Dest] = copied

    def copy_fields(self) -> None:
        form = self._source.Root.get(Name.AcroForm)

        if not isinstance(form, Dictionary):
            return

        widgets = {
            annotation.objgen
            for page in self._pages.values()
            for annotation in _array(page.obj.get(Name.Annots))
            if isinstance(annotation, Dictionary) and annotation.is_indirect
        }
        fields = [
            copied
            for field in _array(form.get(Name.Fields))
            if isinstance(field, Dictionary) and field.is_indirect
            for copied in [self._target.copy_foreign(field)]
            if _keep_widgets(copied, widgets)
        ]

        if not fields:
            return

        root = self._target.Root

        if Name.AcroForm not in root:
            root.AcroForm = self._target.make_indirect(
                Dictionary(Fields=Array())
            )

        target_form = root.AcroForm
        self._name_fields(fields, target_form)
        self._copy_field_defaults(form, fields, target_form)
        target_form.Fields.extend(fields)

        if form.get(Name.NeedAppearances) is True:
            target_form.NeedAppearances = True

        self._target.acroform.invalidate_cache()

    def _name_fields(self, fields: list[Object], form: Object) -> None:
        """Aynı adlı iki alan tek alan sayılır; biri doldurulunca öteki de
        değişmesin."""
        used = {str(field.get(Name.T, "")) for field in form.Fields}

        for field in fields:
            name = str(field.get(Name.T, ""))

            if name not in used:
                continue

            field[Name.T] = next(
                candidate
                for number in count(2)
                for candidate in [f"{name}_{number}"]
                if candidate not in used
            )

    def _copy_field_defaults(
        self,
        form: Object,
        fields: list[Object],
        target_form: Object,
    ) -> None:
        """Alanların yazı tipi kaynaklarını ve varsayılanlarını taşır."""
        renamed: dict[bytes, bytes] = {}

        if isinstance(form.get(Name.DR), Dictionary):
            resources = self._copied(form, Name.DR)

            if Name.DR not in target_form:
                target_form[Name.DR] = resources
            else:
                renamed = _merge_fonts(target_form.DR, resources)

        for key in (Name.DA, Name.Q):
            if key in form:
                for field in fields:
                    if key not in field:
                        field[key] = _detached(form[key])

        if renamed:
            for field in fields:
                _rename_fonts(field, renamed)

    def copy_layers(self) -> None:
        """Katmanlar taşınmazsa gizli katmanlar çıktıda görünür olur."""
        layers = self._source.Root.get(Name.OCProperties)

        if not isinstance(layers, Dictionary) or not isinstance(
            layers.get(Name.D), Dictionary
        ):
            return

        copied = self._copied(self._source.Root, Name.OCProperties)
        config = copied.D

        if config.get(Name.BaseState) == Name.OFF:
            shown = {item.objgen for item in _array(config.get(Name.ON))}
            config[Name.OFF] = Array(
                [
                    layer
                    for layer in _array(copied.get(Name.OCGs))
                    if layer.objgen not in shown
                ]
            )

        for key in (Name.BaseState, Name.ON):
            if key in config:
                del config[key]

        root = self._target.Root

        if Name.OCProperties not in root:
            root.OCProperties = copied
            return

        existing = root.OCProperties
        _extend(existing, copied, Name.OCGs)

        for key in _LAYER_LISTS:
            _extend(existing.D, config, key)

    def copy_outline(self) -> None:
        if Name.Outlines not in self._source.Root:
            return

        try:
            with self._source.open_outline() as outline:
                items = self._copied_items(outline.root)

            with self._target.open_outline() as outline:
                outline.root.extend(items)
        except (*PDF_OBJECT_ERRORS, pikepdf.OutlineStructureError) as error:
            logger.warning(
                "Yer imleri okunamadı (%s)", type(error).__name__
            )

    def _copied_items(
        self, items: Iterable[OutlineItem]
    ) -> list[OutlineItem]:
        copied = []

        for item in items:
            children = self._copied_items(item.children)
            destination = self._destinations.resolve(
                item.destination
                if item.destination is not None
                else _go_to(item.action)
            )
            target = (
                None
                if destination is None
                else self._copied_destination(destination)
            )

            link = _web_link(item.action) if target is None else None

            # Sayfası çıkarılan başlık, alt başlığı kaldıysa durur.
            if target is None and link is None and not children:
                continue

            new_item = OutlineItem(item.title, target, action=link)
            new_item.is_closed = item.is_closed
            new_item.children = children
            copied.append(new_item)

        return copied

    def copy_document_properties(self) -> None:
        """Belgenin başlık ve dil bilgisi; sayfaların tümü duruyorsa ekleri."""
        source, target = self._source, self._target

        if Name.Info in source.trailer:
            for key, value in source.docinfo.items():
                if isinstance(value, pikepdf.String):
                    target.docinfo[key] = _detached(value)

        language = source.Root.get(Name.Lang)

        if isinstance(language, pikepdf.String):
            target.Root.Lang = _detached(language)

        names = source.Root.get(Name.Names)

        if (
            len(self._pages) == len(source.pages)
            and isinstance(names, Dictionary)
            and isinstance(names.get(Name.EmbeddedFiles), Dictionary)
        ):
            target.Root.Names = Dictionary(
                EmbeddedFiles=self._copied(names, Name.EmbeddedFiles)
            )

    def _copied(self, owner: Object, key: Name) -> Object:
        value = owner[key]

        if not value.is_indirect:
            value = self._source.make_indirect(value)

        return self._target.copy_foreign(value)

    def _copied_destination(
        self, destination: tuple[int, list]
    ) -> Array | None:
        index, view = destination
        page = self._pages.get(index)

        if page is None:
            return None

        return Array([page.obj, *(_detached(value) for value in view)])


class _Destinations:
    """Bir PDF'in belge içi hedeflerini (sayfa sırası, görünüm) çözer."""

    def __init__(self, pdf: Pdf) -> None:
        self._pdf = pdf

    # Çoğu belgede bağlantı yoktur; bölmede her parça için kurulmasın.
    @cached_property
    def _pages(self) -> dict[tuple[int, int], int]:
        return {
            page.obj.objgen: index
            for index, page in enumerate(self._pdf.pages)
        }

    @cached_property
    def _named(self) -> dict[str, Object]:
        return _named_destinations(self._pdf)

    def of(self, annotation: Object) -> tuple[int, list] | None:
        if (
            not isinstance(annotation, Dictionary)
            or annotation.get(Name.Subtype) != Name.Link
        ):
            return None

        destination = annotation.get(Name.Dest)

        if destination is None:
            destination = _go_to(annotation.get(Name.A))

        if destination is None:
            return None

        # Çözülemeyen iç hedef çıktıda başka bir belgeye bağlanmasın.
        return self.resolve(destination) or (-1, [])

    def resolve(self, destination: object) -> tuple[int, list] | None:
        if isinstance(destination, (pikepdf.String, pikepdf.Name, str)):
            destination = self._named.get(str(destination).lstrip("/"))

        if isinstance(destination, Dictionary):
            destination = destination.get(Name.D)

        if not isinstance(destination, Array) or not len(destination):
            return None

        page, *view = list(destination)

        if isinstance(page, Dictionary):
            index = self._pages.get(page.objgen)
        elif isinstance(page, int) and 0 <= page < len(self._pages):
            index = page
        else:
            index = None

        if index is None or any(
            isinstance(value, (Dictionary, Array)) for value in view
        ):
            return None

        return index, view


def _named_destinations(pdf: Pdf) -> dict[str, Object]:
    destinations: dict[str, Object] = {}

    try:
        old_style = pdf.Root.get(Name.Dests)

        if isinstance(old_style, Dictionary):
            for name, value in old_style.items():
                destinations[name.lstrip("/")] = value

        names = pdf.Root.get(Name.Names)

        if isinstance(names, Dictionary) and isinstance(
            names.get(Name.Dests), Dictionary
        ):
            for name, value in pikepdf.NameTree(names.Dests).items():
                destinations[str(name).lstrip("/")] = value
    except PDF_OBJECT_ERRORS as error:
        logger.warning("Adlı hedefler okunamadı (%s)", type(error).__name__)

    return destinations


def _go_to(action: object) -> Object | None:
    if isinstance(action, Dictionary) and action.get(Name.S) == Name.GoTo:
        return action.get(Name.D)

    return None


def _web_link(action: object) -> Dictionary | None:
    if (
        isinstance(action, Dictionary)
        and action.get(Name.S) == Name.URI
        and isinstance(action.get(Name.URI), pikepdf.String)
    ):
        return Dictionary(S=Name.URI, URI=_detached(action.URI))

    return None


def _detached(value: object) -> object:
    """Kaynağa bağlı yazı veya adın hedef belgeye konabilen eşi."""
    if isinstance(value, pikepdf.String):
        return pikepdf.String(bytes(value))

    if isinstance(value, Name):
        return Name(str(value))

    return value


def _array(value: object) -> list:
    return list(value) if isinstance(value, Array) else []


def _extend(target: Object, source: Object, key: Name) -> None:
    added = _array(source.get(key))

    if added:
        target[key] = Array([*_array(target.get(key)), *added])


def _keep_widgets(field: Object, widgets: set, depth: int = 0) -> bool:
    """Alan ağacından çıktının sayfalarında olmayan kutuları atar; geriye
    kutu kalmadıysa False döner."""
    if depth > _MAX_FIELD_DEPTH:
        return False

    kids = field.get(Name.Kids)

    if not isinstance(kids, Array):
        return field.objgen in widgets

    kept = [
        kid
        for kid in kids
        if isinstance(kid, Dictionary)
        and _keep_widgets(kid, widgets, depth + 1)
    ]
    field[Name.Kids] = Array(kept)

    return bool(kept)


def _merge_fonts(existing: Object, added: Object) -> dict[bytes, bytes]:
    """Fontları birleştirir; adı çakışanların {eski: yeni} adlarını döner."""
    renamed: dict[bytes, bytes] = {}
    fonts = added.get(Name.Font)

    if not isinstance(fonts, Dictionary):
        return renamed

    if not isinstance(existing.get(Name.Font), Dictionary):
        existing[Name.Font] = Dictionary()

    target = existing.Font

    for name, font in fonts.items():
        new_name = name

        if name in target:
            new_name = next(
                candidate
                for number in count(2)
                for candidate in [f"{name}_{number}"]
                if candidate not in target and candidate not in fonts
            )
            renamed[name[1:].encode()] = new_name[1:].encode()

        target[new_name] = font

    return renamed


def _rename_fonts(
    field: Object, renamed: dict[bytes, bytes], depth: int = 0
) -> None:
    appearance = field.get(Name.DA)

    if isinstance(appearance, pikepdf.String):
        field[Name.DA] = pikepdf.String(
            _RESOURCE_NAME.sub(
                lambda match: b"/" + renamed.get(match[1], match[1]),
                bytes(appearance),
            )
        )

    if depth < _MAX_FIELD_DEPTH:
        for kid in _array(field.get(Name.Kids)):
            if isinstance(kid, Dictionary):
                _rename_fonts(kid, renamed, depth + 1)
