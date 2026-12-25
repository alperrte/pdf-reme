"""İyileştirilmiş PDF'in yayınlanmadan önce kaynakla karşılaştırılması."""

import logging
from collections.abc import Callable, Mapping
from pathlib import Path

import cv2
import numpy as np
import pikepdf
from pikepdf import Name, Stream

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.application.enhancement.errors import (
    EnhancementError,
    EnhancementErrorReason,
)
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import (
    PageSkipped,
    render_page,
)
from pdf_reme.infrastructure.pdf.enhancement.page_content import (
    MarkKind,
    read_marks,
)
from pdf_reme.infrastructure.pdf.enhancement.page_enhancer import (
    EnhancedPage,
)
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS
from pdf_reme.infrastructure.pdf.pdf_output_validator import (
    has_new_syntax_problems,
)
from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

logger = logging.getLogger(__name__)

# Sayfa, küçük kopyanın bu katı büyüklükte çizilip küçültülür.
_RENDER_FACTOR = 4
# Karşılaştırılan karelerin kenarı ve izin verilen parlaklık farkı.
_BLOCK = 4
_MAX_BLOCK_DIFFERENCE = 24
# qpdf bu anahtarı kayıtta kendisi günceller.
_REWRITTEN_ROOT_KEYS = frozenset({"/Extensions"})


def check_output(
    source: Path,
    candidate: Path,
    enhanced: Mapping[int, EnhancedPage],
    cancellation: CancellationToken,
    progress: Callable[[float], None],
) -> None:
    """`enhanced`: sayfa sırası → yapılan iş. Listede olmayan sayfa
    değişmişse, olan sayfa beklenenden farklı görünüyorsa veya metin,
    bağlantı, yer imi kaybolmuşsa EnhancementError yükseltir."""
    try:
        with (
            pikepdf.open(source) as original,
            pikepdf.open(candidate) as output,
            open_document(candidate) as document,
        ):
            _check_document(original, output)
            count = len(output.pages)

            for index, (page, changed) in enumerate(
                zip(original.pages, output.pages)
            ):
                cancellation.raise_if_cancelled()
                progress(index / count)
                done = enhanced.get(index)
                _check_page_frame(page, changed, done)

                if done is None:
                    _require(
                        _content(page) == _content(changed)
                        and _images(page) == _images(changed),
                        "seçilmeyen sayfa",
                    )
                    continue

                _require(
                    _texts(original, page) == _texts(output, changed),
                    "metin",
                )

                if done.thumbnail is not None:
                    _check_appearance(document, index, done.thumbnail)

            cancellation.raise_if_cancelled()
            _require(
                not has_new_syntax_problems(
                    original, output, source, candidate
                ),
                "sözdizimi",
            )
    except (*PDF_OBJECT_ERRORS, LookupError, PageSkipped) as error:
        raise _invalid("okunamıyor") from error


def _check_document(original: pikepdf.Pdf, output: pikepdf.Pdf) -> None:
    _require(not output.is_encrypted, "şifreleme")
    _require(len(original.pages) == len(output.pages), "sayfa sayısı")
    _require(
        set(original.Root.keys()) - _REWRITTEN_ROOT_KEYS
        == set(output.Root.keys()) - _REWRITTEN_ROOT_KEYS,
        "belge yapısı",
    )

    for path in (("/Outlines", "/Count"), ("/AcroForm", "/Fields")):
        _require(
            _size_of(original.Root, *path) == _size_of(output.Root, *path),
            path[0],
        )


def _size_of(root, key: str, detail: str) -> int | None:
    parent = root.get(key)
    value = None if parent is None else parent.get(detail)

    if value is None or isinstance(value, int):
        return value

    return len(value)


def _check_page_frame(
    page: pikepdf.Page,
    changed: pikepdf.Page,
    done: EnhancedPage | None,
) -> None:
    is_cropped = done is not None and done.result.cropped
    _require(
        _numbers(page.mediabox) == _numbers(changed.mediabox)
        and page.rotation == changed.rotation
        and page.obj.get("/UserUnit") == changed.obj.get("/UserUnit")
        and (is_cropped or _numbers(page.cropbox) == _numbers(changed.cropbox)),
        "sayfa boyutu",
    )
    _require(
        len(page.obj.get("/Annots", []))
        == len(changed.obj.get("/Annots", [])),
        "annotation",
    )


def _check_appearance(document, index: int, expected: np.ndarray) -> None:
    height, width = expected.shape
    drawn = render_page(
        document, index, (width * _RENDER_FACTOR, height * _RENDER_FACTOR)
    )
    shown = cv2.resize(
        cv2.cvtColor(drawn, cv2.COLOR_RGB2GRAY),
        (width, height),
        interpolation=cv2.INTER_AREA,
    )
    difference = cv2.absdiff(shown, expected)
    blocks = cv2.resize(
        difference,
        (max(1, width // _BLOCK), max(1, height // _BLOCK)),
        interpolation=cv2.INTER_AREA,
    )
    _require(int(blocks.max()) <= _MAX_BLOCK_DIFFERENCE, "görüntü")


def _numbers(box) -> list[float]:
    return [round(float(value), 3) for value in box]


def _content(page: pikepdf.Page) -> bytes:
    contents = page.obj.get("/Contents")

    if contents is None:
        return b""

    streams = [contents] if isinstance(contents, Stream) else contents

    return b"\n".join(stream.read_bytes() for stream in streams)


def _images(page: pikepdf.Page) -> dict[str, tuple]:
    """Görsellerin boyutu ve kodlaması; sıkıştırılmış verinin uzunluğu,
    kayıtta yalnızca eski filtrelerde değişebilir."""
    images = {}

    for name, item in page.resources.get("/XObject", {}).items():
        if isinstance(item, Stream) and item.get("/Subtype") == Name.Image:
            is_jpeg = item.get("/Filter") == Name.DCTDecode
            images[name] = (
                int(item.Width),
                int(item.Height),
                item.read_raw_bytes() if is_jpeg else None,
            )

    return images


def _texts(pdf: pikepdf.Pdf, page: pikepdf.Page) -> list[bytes]:
    return [
        mark.text
        for mark in read_marks(pdf, page)
        if mark.kind == MarkKind.TEXT and not mark.is_drawn_text
    ]


def _require(condition: bool, subject: str) -> None:
    if not condition:
        raise _invalid(subject)


def _invalid(subject: str) -> EnhancementError:
    logger.error("İyileştirme çıktısı doğrulanamadı: %s", subject)

    return EnhancementError(
        EnhancementErrorReason.OUTPUT_INVALID,
        "İyileştirilmiş PDF doğrulanamadı; çıktı oluşturulmadı.",
    )
