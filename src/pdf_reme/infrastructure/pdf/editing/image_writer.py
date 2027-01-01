"""Görsel değişikliklerinin içeriğe yazılması.

Yalnızca görseli çizen komutlar değişir. Aynı verinin öbür kullanımları, form
ve kaynak sözlükleri `ContentScope` sayesinde olduğu gibi kalır."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from pikepdf import Array, Object, Stream

from pdf_reme.application.editing.images import (
    ImagePlacement,
    PageImage,
)
from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.domain.document.editability import EditabilityReason
from pdf_reme.domain.document.geometry import Box, Matrix
from pdf_reme.domain.document.occurrences import (
    FormOccurrence,
    ImageOccurrence,
)
from pdf_reme.domain.document.page_content import PageContent
from pdf_reme.domain.document.source import (
    FormPath,
    ResourceCategory,
    SourceReference,
)
from pdf_reme.domain.document.text import Color
from pdf_reme.domain.document.values import DocumentValueError
from pdf_reme.infrastructure.pdf.content.budget import (
    ContentBudget,
    ContentLimits,
)
from pdf_reme.infrastructure.pdf.content.instructions import (
    Instruction,
    read_instructions,
)
from pdf_reme.infrastructure.pdf.content.source_map import ContentStreams
from pdf_reme.infrastructure.pdf.editing.added_text import (
    isolation,
    stream_objects,
)
from pdf_reme.infrastructure.pdf.editing.content_patch import Patch
from pdf_reme.infrastructure.pdf.editing.image_block import (
    CLIPS,
    CLOSE_MARK,
    CONCAT,
    END_PATH,
    OPEN_MARKS,
    PATH_OPERATORS,
    RESTORE,
    SAVE,
    STATE_OPERATORS,
    BlockClip,
    ImageBlock,
    block_command,
    block_span,
    color_command,
    read_blocks,
)
from pdf_reme.infrastructure.pdf.editing.scope_writer import (
    ContentScope,
    decoded_stream,
    dictionary,
    extended,
    free_names,
)
from pdf_reme.infrastructure.pdf.editing.working_document import (
    PageObjects,
    WorkingDocument,
)

_XOBJECT = ResourceCategory.XOBJECT
_IMAGE_PREFIX = "Im"
# Hiçbir şey boyamayan komutlar.
_SILENT = (
    STATE_OPERATORS
    | PATH_OPERATORS
    | CLIPS
    | OPEN_MARKS
    | {SAVE, RESTORE, CONCAT, END_PATH, CLOSE_MARK, "MP", "DP", "BX", "EX"}
)


@dataclass(frozen=True, slots=True)
class ImageTarget:
    """Değişikliğin yazılacağı komut: görselin kendisi veya görselden başka
    bir şey boyamayan formu çizen `Do`."""

    command: SourceReference
    # Komutun uzayından kullanıcı uzayına.
    matrix: Matrix
    block: ImageBlock

    @property
    def path(self) -> FormPath:
        return self.command.form_path


def page_images(
    document: WorkingDocument,
    content: PageContent,
    check_cancelled: Callable[[], None],
) -> tuple[PageImage, ...]:
    """Kırpılmamış görsel için sayfa yeniden okunmaz."""
    wanted: dict[FormPath, list[int]] = {}

    for image in content.images:
        if image.is_clipped:
            wanted.setdefault(image.source.form_path, []).append(
                image.source.instruction
            )

    crops: dict[tuple[FormPath, int], Box | None] = {}

    for path, instructions in wanted.items():
        blocks = read_blocks(
            ContentScope(document, content, path).streams,
            instructions,
            check_cancelled,
        )

        for instruction, block in blocks.items():
            found = block.crop()

            if found is not None:
                crops[path, instruction] = found[0]

    return tuple(
        PageImage(
            image,
            ImagePlacement(
                image.matrix,
                crops.get((image.source.form_path, image.source.instruction)),
            ),
        )
        for image in content.images
    )


def image_target(
    document: WorkingDocument,
    content: PageContent,
    command: SourceReference,
    matrix: Matrix,
    check_cancelled: Callable[[], None],
) -> ImageTarget:
    """`command`: görseli veya formu çizen komut."""
    block = read_blocks(
        ContentScope(document, content, command.form_path).streams,
        {command.instruction},
        check_cancelled,
    ).get(command.instruction)

    if block is None:
        raise EditRefusedError(EditabilityReason.DAMAGED_CONTENT)

    return ImageTarget(command, matrix, block)


def carrier_target(
    document: WorkingDocument,
    content: PageContent,
    target: ImageTarget,
    check_cancelled: Callable[[], None],
) -> ImageTarget:
    """Görselle birlikte taşınacak en dıştaki form. Yalnızca görseli içeren
    formun sınır kutusu da görsele aittir; yerinde kalsaydı onu keserdi."""
    forms = {form.content_path: form for form in content.forms}

    while target.path:
        scope = ContentScope(document, content, target.path)

        if not _paints_only(scope.streams, target.block, check_cancelled):
            break

        form = forms[target.path]
        matrix = _command_matrix(document, form)

        if matrix is None:
            break

        target = image_target(
            document, content, form.source, matrix, check_cancelled
        )

    return target


def _command_matrix(
    document: WorkingDocument, form: FormOccurrence
) -> Matrix | None:
    """`FormOccurrence.matrix`, formun kendi `/Matrix` değerini de içerir."""
    own = document.resource(form.resource).get("/Matrix")

    try:
        return (
            form.matrix
            if own is None
            else Matrix(*map(float, own)).inverse() @ form.matrix
        )
    except (DocumentValueError, TypeError, ValueError):
        return None


def _paints_only(
    streams: ContentStreams,
    block: ImageBlock,
    check_cancelled: Callable[[], None],
) -> bool:
    is_alone = True

    def check(item: Instruction) -> None:
        nonlocal is_alone
        is_alone &= item.operator in _SILENT or item.index in block.instructions

    return (
        read_instructions(
            streams, check, ContentBudget(ContentLimits(), check_cancelled)
        )
        and is_alone
    )


def delete_image(
    document: WorkingDocument, content: PageContent, image: ImageOccurrence
) -> None:
    ContentScope(document, content, image.source.form_path).write(
        [Patch(image.source.span, b" ")], {}
    )


def change_image(
    document: WorkingDocument,
    content: PageContent,
    image: ImageOccurrence,
    placement: ImagePlacement,
    replacement: Stream | None,
    check_cancelled: Callable[[], None],
) -> None:
    """`placement`, görsel verisinin kendi birim karesine göredir."""
    target = image_target(
        document, content, image.source, image.matrix, check_cancelled
    )
    visible = target.block.crop()

    if visible is None:
        raise EditRefusedError(EditabilityReason.INVALID_GEOMETRY)

    crop, clips = visible

    if replacement is None and placement.crop == crop:
        _write_moved(
            document,
            content,
            carrier_target(document, content, target, check_cancelled),
            image.matrix.inverse() @ placement.matrix,
        )
        return

    scope = ContentScope(document, content, target.path)
    outer = target.block.outer(image.matrix)
    local = placement.matrix @ outer.inverse()
    additions = {}

    if replacement is None:
        paint = b"\n".join(scope.source_bytes(image.source.span))
        clips = _moved(clips, target.block.local, local)
    else:
        # Yolla belirlenmiş çerçeve yeni görselin de çerçevesidir.
        name = next(iter(scope.new_names(_XOBJECT, _IMAGE_PREFIX)))
        paint = _draw(name)
        additions = {_XOBJECT: {name: replacement}}

    scope.write(
        [
            Patch(
                block_span(scope.streams, target.block),
                block_command(
                    target.block, local, clips, placement.crop, paint
                ),
            )
        ],
        additions,
    )


def _write_moved(
    document: WorkingDocument,
    content: PageContent,
    target: ImageTarget,
    motion: Matrix,
) -> None:
    """`motion`: kullanıcı uzayında eski yerden yenisine."""
    scope = ContentScope(document, content, target.path)
    block = target.block
    local = target.matrix @ motion @ block.outer(target.matrix).inverse()
    # Formun kendi birim karesi yoktur; kırpmaları yol olarak kalır.
    is_image = any(image.source == target.command for image in content.images)
    crop, clips = block.crop() if is_image else (None, block.clips)
    scope.write(
        [
            Patch(
                block_span(scope.streams, block),
                block_command(
                    block,
                    local,
                    _moved(clips, block.local, local),
                    crop,
                    b"\n".join(scope.source_bytes(target.command.span)),
                ),
            )
        ],
        {},
    )


def _moved(
    clips: Sequence[BlockClip], old: Matrix, new: Matrix
) -> tuple[BlockClip, ...]:
    """Görselle birlikte giden kırpma yolları."""
    motion = old.inverse() @ new

    return tuple(
        replace(clip, matrix=clip.matrix @ motion) for clip in clips
    )


def insert_image(
    document: WorkingDocument,
    base: PageObjects,
    image: Object,
    placement: ImagePlacement,
    color: Color | None,
    check_cancelled: Callable[[], None],
) -> PageObjects:
    """`base` sayfasının üstüne. Sayfayı değiştirmez; sonucu çağıran yerine
    koyar. `color`, şablon görselin boyandığı renktir."""
    streams = stream_objects(base.contents)
    resources = dictionary(base.resources)
    name = next(iter(free_names(resources, _XOBJECT, _IMAGE_PREFIX)))

    if not _keeps_initial_state(streams, check_cancelled):
        opening, closing = isolation(streams, check_cancelled)
        streams = [
            document.new_stream(opening),
            *streams,
            document.new_stream(closing),
        ]

    command = block_command(
        ImageBlock(
            0, 0, 0, 0, states=() if color is None else (color_command(color),)
        ),
        placement.matrix,
        (),
        placement.crop,
        _draw(name),
    )

    return PageObjects(
        Array([*streams, document.new_stream(command.strip())]),
        extended(resources, {_XOBJECT: {name: image}}),
    )


def _keeps_initial_state(
    streams: Sequence[Object], check_cancelled: Callable[[], None]
) -> bool:
    """İçerik, ardından geleni etkileyecek bir şey bırakmıyor mu? Böyle
    sayfaya art arda eklenen görseller içeriği sarmaz."""
    depth = 0
    is_contained = True

    def check(item: Instruction) -> None:
        nonlocal depth, is_contained

        if item.operator == SAVE:
            depth += 1
        elif item.operator == RESTORE:
            depth -= 1
            is_contained &= depth >= 0
        elif not depth:
            is_contained = False

    return (
        read_instructions(
            ContentStreams([decoded_stream(item) for item in streams]),
            check,
            ContentBudget(ContentLimits(), check_cancelled),
        )
        and is_contained
        and not depth
    )


def image_object(
    document: WorkingDocument, image: ImageOccurrence
) -> Stream | None:
    """Satır içi görselin nesnesi yoktur."""
    return (
        None
        if image.resource is None
        else document.resource(image.resource)
    )


def color_spaces(
    document: WorkingDocument, content: PageContent, image: ImageOccurrence
) -> Mapping[str, Object]:
    """Satır içi görselin adıyla kullanabileceği renk uzayları."""
    resources = ContentScope(
        document, content, image.source.form_path
    ).resources

    return dict(dictionary(resources.get("/ColorSpace")).items())


def _draw(name: str) -> bytes:
    return b"%s Do" % name.encode()

