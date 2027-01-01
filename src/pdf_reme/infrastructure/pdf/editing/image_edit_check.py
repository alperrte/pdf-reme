"""Görsel değişikliğinin, onu yazan koddan bağımsız denetimi.

Sorular: yalnızca istenen komutlar mı değişti; öbür harf ve görseller yerinde
mi; görsel istenen yerde gerçekten görünüyor mu; başka bir içeriği mi örttü?

Görünürlük, görselin yerine aynı saydamlık maskesini taşıyan düz beyaz ve düz
siyah bir görsel konarak ölçülür: iki çizimin farkı, pikselin ne kadarının
görselden geldiğidir. Böylece görselin kendi renkleri sonucu etkilemez."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import cv2
import numpy as np
from pikepdf import Array, Dictionary, Name, Object, Stream

from pdf_reme.application.editing.images import ImagePlacement, PageImage
from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.domain.document.geometry import Box, Quad
from pdf_reme.domain.document.source import FormPath, ResourceCategory
from pdf_reme.domain.document.text import (
    Color,
    TextRenderingMode,
    Unresolved,
)
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.instructions import (
    Instruction,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.editing.content_patch import Patch
from pdf_reme.infrastructure.pdf.editing.document_comparison import (
    GraphComparison,
)
from pdf_reme.infrastructure.pdf.editing.glyph_check import (
    READ_ERRORS,
    are_same_letters,
    is_near,
)
from pdf_reme.infrastructure.pdf.editing.image_block import (
    CLIPS,
    CONCAT,
    END_PATH,
    PATH_OPERATORS,
    RESTORE,
    SAVE,
    STATE_OPERATORS,
    color_command,
    numbers,
)
from pdf_reme.infrastructure.pdf.editing.image_writer import (
    carrier_target,
    image_target,
    page_images,
)
from pdf_reme.infrastructure.pdf.editing.page_comparison import (
    ContentChange,
    PageDocument,
    content_change,
    drawn_object,
)
from pdf_reme.infrastructure.pdf.editing.page_view import (
    INK,
    PageView,
    differs,
    user_quads,
)
from pdf_reme.infrastructure.pdf.editing.pixel_area import PixelArea
from pdf_reme.infrastructure.pdf.editing.qt_text import qt_page_text
from pdf_reme.infrastructure.pdf.editing.scope_writer import (
    decoded_stream,
    free_names,
)
from pdf_reme.infrastructure.pdf.editing.working_document import PageObjects

Refusal = EditRefusalReason

_CONTENTS, _RESOURCES = "/Contents", "/Resources"
_DRAW, _INLINE = "Do", "BI"
_PAINT = frozenset({_DRAW, _INLINE})
# Görselin yerini ve kırpmasını belirleyenler.
_GEOMETRY = (
    PATH_OPERATORS | CLIPS | {SAVE, RESTORE, CONCAT, END_PATH}
)
_INSERTED = frozenset({SAVE, CONCAT, "re", "W", END_PATH, _DRAW, RESTORE})
_COLORS = frozenset({"g", "rg", "k"})
_OPENING = frozenset({SAVE})
_CLOSING = frozenset({"ET", "EX", "EMC", RESTORE})
_XOBJECT = ResourceCategory.XOBJECT
_PROBE_PREFIX = "Probe"
_WHITE = 255
# PDFium görselin kenarını tam piksele yuvarlar.
_EDGE = np.ones((5, 5), np.uint8)
# Kırpma kutusunun birim karedeki payı.
_CROP_TOLERANCE = 1e-3
# Bir harfin üstünde ortalama bu kadar görünen görsel onu örtmüştür.
_COVERED_TEXT = 0.3
_COVERED_IMAGE = 0.5
# Görünmeyen kısım eskisinden bu kadar çok büyürse kullanıcıya sorulur.
_HIDDEN_PART = 0.05
_PAINTED_PART = 0.5


@dataclass(frozen=True, slots=True)
class ExpectedImage:
    """Görselin değişiklikten sonraki hali."""

    placement: ImagePlacement
    # Yeni konan görselin verisi; None ise eskisi kullanılır.
    data: Object | None = None
    # Eklenen şablon görselin rengi.
    color: Color | None = None


def check_image_edit(
    before: Path,
    after: Path,
    index: int | None,
    expected: ExpectedImage | None,
    *,
    allows_covering: bool,
    check_cancelled: Callable[[], None],
) -> None:
    """Dosyalar sayfanın tek sayfalık kopyalarıdır. `index`, değişen görselin
    içerikteki sırasıdır; eklenende None. `expected` None ise görsel
    silinmiştir. İstenenden başka bir sonuç EditRefusedError verir."""
    try:
        with (
            PageView.open(before, check_cancelled) as old,
            PageView.open(after, check_cancelled) as new,
        ):
            if index is None:
                _check_inserted(old, new, expected, check_cancelled)
            else:
                _check_changed(old, new, index, expected, check_cancelled)

            target = _check_reading(old, new, index, expected, check_cancelled)

            if qt_page_text(before) != qt_page_text(after):
                raise EditRefusedError(Refusal.UNSELECTED_TEXT_CHANGED)

            _check_view(
                old,
                new,
                index,
                target,
                expected is not None and expected.data is not None,
                allows_covering,
            )
    except READ_ERRORS as error:
        raise EditRefusedError(Refusal.INVALID_OUTPUT) from error


def _check_changed(
    old: PageView,
    new: PageView,
    index: int,
    expected: ExpectedImage | None,
    check_cancelled: Callable[[], None],
) -> None:
    image = old.content.images[index]
    files = [PageDocument(view.root, view.page) for view in (old, new)]

    if expected is None:
        scopes = [(image.source.form_path, [image.source.instruction])]
    else:
        target = image_target(
            old.document,
            old.content,
            image.source,
            image.matrix,
            check_cancelled,
        )
        # Görselden başka bir şey içermeyen form, görselle birlikte taşınır.
        carrier = carrier_target(
            old.document, old.content, target, check_cancelled
        )
        scopes = [
            (item.path, item.block.instructions)
            for item in dict.fromkeys((target, carrier))
        ]

    for path, edited in scopes:
        change = content_change(*files, path, edited, check_cancelled)

        if change is not None and _is_allowed(
            change, expected, check_cancelled
        ):
            return

    raise EditRefusedError(Refusal.UNSELECTED_CONTENT_CHANGED)


def _is_allowed(
    change: ContentChange,
    expected: ExpectedImage | None,
    check_cancelled: Callable[[], None],
) -> bool:
    old, new = (
        [item for item in items if item.operator in _PAINT]
        for items in (change.edited, change.written)
    )

    if len(old) != 1:
        return False

    if expected is None:
        return not change.written

    return (
        len(new) == 1
        and _states(change.edited) == _states(change.written)
        and (
            _has_data(
                change.resources, new[0], expected.data, check_cancelled
            )
            if expected.data is not None
            else old[0].operator == new[0].operator
            and old[0].operands == new[0].operands
        )
    )


def _states(items: Sequence[Instruction]) -> list[tuple[str, object]]:
    """Yere ilişkin olmayan komutlar sırasıyla aynı kalır. Bloğun sonundaki
    `Q`nun geri aldığı, görselden sonraki durum değişikliği kalkabilir."""
    found = []
    ignored = _GEOMETRY | _PAINT
    is_block = [items[0].operator, items[-1].operator] == [SAVE, RESTORE]

    for item in items:
        if item.operator in _PAINT and is_block:
            ignored |= STATE_OPERATORS

        if item.operator not in ignored:
            found.append((item.operator, item.operands))

    return found


def _has_data(
    resources: Object | None,
    command: Instruction,
    data: Object,
    check_cancelled: Callable[[], None],
) -> bool:
    drawn = (
        drawn_object(resources, command.operands)
        if resources is not None and command.operands
        else None
    )

    return drawn is not None and GraphComparison(check_cancelled).same(
        data, drawn
    )


def _check_inserted(
    old: PageView,
    new: PageView,
    expected: ExpectedImage,
    check_cancelled: Callable[[], None],
) -> None:
    comparison = GraphComparison(check_cancelled)
    budget = ContentBudget(ContentLimits(), check_cancelled)
    base, composed = (_streams(view.page) for view in (old, new))
    *kept, added = composed
    resources = new.page.get(_RESOURCES)

    if len(kept) != len(base):
        # Sayfanın bıraktığı durum, saran iki akışla kapatılmıştır.
        is_wrapped = (
            len(kept) == len(base) + 2
            and _instructions(kept[0], _OPENING, budget) is not None
            and _instructions(kept[-1], _CLOSING, budget) is not None
        )
        kept = kept[1:-1] if is_wrapped else []

    commands = _instructions(
        added,
        _INSERTED if expected.color is None else _INSERTED | _COLORS,
        budget,
    )

    if not (
        comparison.pair(old.page, new.page)
        and comparison.same(old.root, new.root)
        and comparison.same_entries(
            old.page, new.page, frozenset({_CONTENTS, _RESOURCES})
        )
        and len(kept) == len(base)
        and all(map(comparison.same, base, kept))
        and comparison.keeps_resources(
            old.page.get(_RESOURCES, Dictionary()), resources
        )
        and commands is not None
        and [item.operator for item in commands].count(_DRAW) == 1
        and all(
            _has_data(resources, item, expected.data, check_cancelled)
            for item in commands
            if item.operator == _DRAW
        )
    ):
        raise EditRefusedError(Refusal.UNSELECTED_CONTENT_CHANGED)


def _streams(page: Object) -> list[Object]:
    contents = page.get(_CONTENTS)

    if contents is None:
        return []

    return list(contents) if isinstance(contents, Array) else [contents]


def _instructions(
    stream: Object, allowed: frozenset[str], budget: ContentBudget
) -> list[Instruction] | None:
    """Başka komut varsa None."""
    found: list[Instruction] = []
    is_read = read_instructions(
        ContentStreams([decoded_stream(stream)]), found.append, budget
    )

    return (
        found
        if is_read
        and all(
            item.operands is not None and item.operator in allowed
            for item in found
        )
        else None
    )


def _check_reading(
    old: PageView,
    new: PageView,
    index: int | None,
    expected: ExpectedImage | None,
    check_cancelled: Callable[[], None],
) -> PageImage | None:
    """Yeniden okunan sayfadaki görsel; silinmişse None."""
    letters = [view.content.glyphs for view in (old, new)]

    if (
        len(letters[0]) != len(letters[1])
        or not are_same_letters(*letters)
        or not is_near(*map(user_quads, letters))
    ):
        raise EditRefusedError(Refusal.UNSELECTED_TEXT_CHANGED)

    before, after = (
        list(page_images(view.document, view.content, check_cancelled))
        for view in (old, new)
    )

    if index is not None:
        before.pop(index)

    target = None

    if expected is not None:
        if len(after) != len(before) + 1:
            raise EditRefusedError(Refusal.IMAGE_MISMATCH)

        target = after.pop(len(before) if index is None else index)

    if len(before) != len(after) or not all(map(_is_same, before, after)):
        raise EditRefusedError(Refusal.UNSELECTED_CONTENT_CHANGED)

    if target is not None and not _is_placed(
        target.placement, expected.placement
    ):
        raise EditRefusedError(Refusal.IMAGE_MISMATCH)

    if (
        expected is not None
        and expected.color is not None
        and not _is_color(target.occurrence.color, expected.color)
    ):
        raise EditRefusedError(Refusal.IMAGE_MISMATCH)

    return target


def _is_color(found: Color | Unresolved, wanted: Color) -> bool:
    return (
        isinstance(found, Color)
        and found.space is wanted.space
        and np.allclose(found.components, wanted.components, atol=1e-6)
    )


def _is_same(old: PageImage, new: PageImage) -> bool:
    first, second = old.occurrence, new.occurrence

    return _is_placed(old.placement, new.placement) and (
        first.is_clipped,
        first.is_doubtful,
        first.reasons,
        first.is_blended,
        first.has_soft_mask_state,
        first.color,
    ) == (
        second.is_clipped,
        second.is_doubtful,
        second.reasons,
        second.is_blended,
        second.has_soft_mask_state,
        second.color,
    )


def _is_placed(found: ImagePlacement, wanted: ImagePlacement) -> bool:
    if not is_near(_corners(found.quad), _corners(wanted.quad)):
        return False

    if found.crop is None or wanted.crop is None:
        return found.crop is wanted.crop

    return all(
        abs(first - second) <= _CROP_TOLERANCE
        for first, second in zip(
            (found.crop.left, found.crop.bottom, found.crop.right, found.crop.top),
            (
                wanted.crop.left,
                wanted.crop.bottom,
                wanted.crop.right,
                wanted.crop.top,
            ),
            strict=True,
        )
    )


def _corners(quad: Quad) -> np.ndarray:
    return np.array([(point.x, point.y) for point in quad.corners])


def _check_view(
    old: PageView,
    new: PageView,
    index: int | None,
    target: PageImage | None,
    has_new_data: bool,
    allows_covering: bool,
) -> None:
    source = None if index is None else _ImageView(old, index)
    result = None

    if target is not None:
        place = len(old.content.images) if index is None else index
        result = _ImageView(new, place, target.placement)

    rests = [
        view.full if image is None else image.rest
        for view, image in ((old, source), (new, result))
    ]

    if old.size != new.size or differs(*rests).any():
        raise EditRefusedError(Refusal.UNSELECTED_CONTENT_CHANGED)

    if result is None:
        return

    if (differs(new.full, result.rest) & ~result.outline).any():
        raise EditRefusedError(Refusal.IMAGE_MISMATCH)

    if not (result.alone > INK).any():
        raise EditRefusedError(Refusal.OUTSIDE_VISIBLE_AREA)

    if not (result.visible > INK).any():
        raise EditRefusedError(Refusal.HIDDEN_RESULT)

    if has_new_data and not result.is_painted:
        raise EditRefusedError(Refusal.IMAGE_UNREADABLE)

    allowed = cv2.dilate(result.alone, _EDGE) > 0

    if ((result.visible > INK) & ~allowed).any():
        raise EditRefusedError(Refusal.IMAGE_MISMATCH)

    if not allows_covering:
        _check_covering(source, result)


def _check_covering(source: "_ImageView | None", result: "_ImageView") -> None:
    reasons = set()

    if _covers_text(source, result):
        reasons.add(Refusal.COVERS_TEXT)

    if _covers_image(source, result):
        reasons.add(Refusal.COVERS_IMAGE)

    if result.hidden_part > _HIDDEN_PART and (
        source is None
        or result.hidden_part > source.hidden_part + _HIDDEN_PART
    ):
        reasons.add(Refusal.PARTLY_HIDDEN)

    if reasons:
        raise EditRefusedError(*reasons)


def _covers_text(source: "_ImageView | None", result: "_ImageView") -> bool:
    """Görselden önce yazılmış ve şimdiye kadar okunan bir harf örtüldü mü?"""
    view = result.view
    glyphs = [
        glyph
        for glyph in view.content.glyphs
        if _order(glyph.source) < result.order
        and glyph.style.rendering_mode is not TextRenderingMode.INVISIBLE
    ]

    if not glyphs:
        return False

    quads = view.quads(glyphs)
    touched = quads[result.area.touches(quads)]

    return any(
        result.coverage(area) > _COVERED_TEXT
        and (source is None or source.coverage(area) <= _COVERED_TEXT)
        and _has_ink(area.crop(result.rest))
        for area in map(PixelArea.around, touched[:, None])
    )


def _has_ink(pixels: np.ndarray) -> bool:
    return bool(
        pixels.size and (np.ptp(pixels, axis=(0, 1)) > INK).any()
    )


def _covers_image(source: "_ImageView | None", result: "_ImageView") -> bool:
    view = result.view

    return any(
        result.coverage(area) > _COVERED_IMAGE
        and (source is None or source.coverage(area) <= _COVERED_IMAGE)
        for image in view.content.images
        if _order(image.source) < result.order and not image.reasons
        for area in [
            PixelArea.around(view.pixels(_corners(image.quad))[None])
        ]
    )


def _order(source: object) -> tuple[int, ...]:
    """Boyama sırası: formun içi, formu çizen komutun yerindedir."""
    return (*source.form_path, source.instruction)


class _ImageView:
    """Sayfadaki bir görselin çizimleri; yalnızca sorulanlar çizilir."""

    def __init__(
        self,
        view: PageView,
        index: int,
        placement: ImagePlacement | None = None,
    ) -> None:
        self.view = view
        self._image = view.content.images[index]
        self._placement = placement or ImagePlacement(self._image.matrix)
        self.order = _order(self._image.source)

    @cached_property
    def rest(self) -> np.ndarray:
        """Görselin boyanmadığı sayfa."""
        return self.view.without({self._image.source})

    @cached_property
    def area(self) -> PixelArea:
        return PixelArea.around(
            self.view.pixels(_corners(self._placement.outline))[None]
        )

    @cached_property
    def outline(self) -> np.ndarray:
        """Görünen alanın pikselleri, yuvarlama payıyla."""
        width, height = self.view.size
        mask = np.zeros((height, width), np.uint8)
        # Tam sayı sınırını aşan köşe, sayfanın dışında nerede olduğu önemsiz
        # bir noktadır.
        limit = 2**20
        corners = self.view.pixels(_corners(self._placement.outline))
        cv2.fillPoly(
            mask,
            [np.round(np.clip(corners, -limit, limit)).astype(np.int32)],
            1,
        )

        return cv2.dilate(mask, _EDGE) > 0

    @cached_property
    def visible(self) -> np.ndarray:
        """Piksel başına görselden gelen pay, 0-255."""
        path: FormPath = self._image.source.form_path
        scope = self.view.scope(path)
        name = next(iter(scope.new_names(_XOBJECT, _PROBE_PREFIX)))

        return _share(
            *(
                self.view.changed(
                    path,
                    [Patch(self._image.source.span, _draw(name))],
                    {_XOBJECT: {name: probe}},
                )
                for probe in self._probes
            )
        )

    @cached_property
    def alone(self) -> np.ndarray:
        """Görsel boş sayfada, tek başına çizilse görünecek pay."""
        return _share(*(self._drawn_alone(b"", item) for item in self._probes))

    @property
    def is_painted(self) -> bool:
        """Kendi verisi de, yerini tutan örnek görsel gibi boyanıyor mu?"""
        content = self.view.content
        document = self.view.document
        color = self._image.color
        fill = b"" if not isinstance(color, Color) else color_command(color)
        on_dark, on_light = (
            self._drawn_alone(
                b"%d g %s re f %s"
                % (shade, _box_numbers(content.geometry.visible_box), fill),
                document.resource(self._image.resource),
            )
            for shade in (0, 1)
        )
        opacity = _WHITE - cv2.subtract(on_light, on_dark).min(axis=2)

        return opacity.sum(dtype=float) > (
            _PAINTED_PART * self.alone.sum(dtype=float)
        )

    def _drawn_alone(self, start: bytes, image: Object) -> np.ndarray:
        name = next(iter(free_names(Dictionary(), _XOBJECT, _PROBE_PREFIX)))
        matrix, crop = self._placement.matrix, self._placement.crop
        clip = (
            b""
            if crop is None
            else b"%s re W n " % _box_numbers(crop)
        )
        command = b"%s q %s cm %s%s Q" % (
            start,
            numbers(
                (matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f)
            ),
            clip,
            _draw(name),
        )

        return self.view.replaced(
            PageObjects(
                self.view.document.pdf.make_stream(command),
                Dictionary(XObject=Dictionary({name: image})),
            )
        )

    @cached_property
    def hidden_part(self) -> float:
        """Üstüne çizilenler, belgedeki kırpmalar ve sayfanın kenarı
        yüzünden görünmeyen pay."""
        whole = self.alone.sum(dtype=float)
        shown = self.visible.sum(dtype=float) / whole if whole else 1.0

        return max(0.0, 1 - shown * self._part_on_page)

    @property
    def _part_on_page(self) -> float:
        width, height = self.view.size
        corners = self.view.pixels(
            _corners(self._placement.outline)
        ).astype(np.float32)
        page = np.array(
            [(0, 0), (width, 0), (width, height), (0, height)], np.float32
        )
        area = cv2.contourArea(corners)
        shared, _ = cv2.intersectConvexConvex(corners, page)

        return shared / area if area else 1.0

    def coverage(self, area: PixelArea) -> float:
        part = area.crop(self.visible)

        return float(part.mean()) / _WHITE if part.size else 0.0

    @cached_property
    def _probes(self) -> tuple[Stream, Stream]:
        reference = self._image.resource
        image = (
            None
            if reference is None
            else self.view.document.resource(reference)
        )

        return tuple(
            _probe(self.view, image, shade) for shade in (0, _WHITE)
        )


def _probe(view: PageView, image: Object | None, shade: int) -> Stream:
    probe = view.document.pdf.make_stream(
        bytes([shade]),
        Type=Name.XObject,
        Subtype=Name.Image,
        Width=1,
        Height=1,
        ColorSpace=Name.DeviceGray,
        BitsPerComponent=8,
    )

    if image is None:
        return probe

    if image.get("/ImageMask", False):
        probe.Mask = image
        return probe

    for key in ("/SMask", "/Mask"):
        mask = image.get(key)

        # Renk aralığıyla verilen maske örnek görselin renklerine uymaz.
        if isinstance(mask, Stream):
            probe[key] = _without_matte(view, mask)
            break

    return probe


def _without_matte(view: PageView, mask: Stream) -> Stream:
    """`/Matte`, maskeyle görselin aynı boyda olmasını ister."""
    if "/Matte" not in mask:
        return mask

    copy = view.document.pdf.make_stream(mask.read_raw_bytes())

    for key, value in mask.items():
        if key not in ("/Matte", "/Length"):
            copy[key] = value

    return copy


def _box_numbers(box: Box) -> bytes:
    return numbers((box.left, box.bottom, box.width, box.height))


def _share(dark: np.ndarray, light: np.ndarray) -> np.ndarray:
    return cv2.subtract(light, dark).max(axis=2)


def _draw(name: str) -> bytes:
    return b"%s Do" % name.encode()
