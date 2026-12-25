"""Üretilen PDF'te kaynakta olmayan sözdizimi sorunlarını arar."""

import hashlib
import re
from collections import Counter
from collections.abc import Callable, Iterator
from io import BytesIO
from pathlib import Path

import pikepdf
from pikepdf import Name, StreamDecodeLevel
from PIL import JpegImagePlugin

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
)
from pdf_reme.infrastructure.pdf.pdf_image_support import single_item
from pdf_reme.infrastructure.pdf.pdf_image_usage import PDF_OBJECT_ERRORS

# Hızlı denetimin bittiği yer; kalanı yalnızca sorunlu belgelerde gereken
# tam denetimdir.
_QUICK_CHECK_END = 0.5
# qpdf bu kodlamaları çözmez; tam denetim de onları atlar.
_OPAQUE_FILTERS = frozenset(
    {"/CCITTFaxDecode", "/JBIG2Decode", "/JPXDecode"}
)
# Kayıtta nesne numaraları değişir.
_REFERENCE = re.compile(rb"\d+ \d+ R")
# qpdf uyarılarında dosyaya göre değişen konum ve sayılar.
_WARNING_LOCATION = re.compile(r"^.*?(?:offset \d+|object \d+ \d+)\)?: ")
_NUMBER = re.compile(r"\d+")


def has_new_syntax_problems(
    source: Path,
    candidate: Path,
    cancellation: CancellationToken,
    progress: Callable[[float], None] | None = None,
    changed_data_is_checked: bool = False,
) -> bool:
    """Gerçek PDF'ler uyarıyla gelebilir; yalnızca kaynakta olmayan yeni
    sorunlar sayılır. `changed_data_is_checked`: çağıran, değişen her
    veriyi zaten çözüp denetledi."""
    report = progress or (lambda ratio: None)

    with (
        pikepdf.open(source) as original,
        pikepdf.open(candidate) as output,
    ):
        if _is_clean(
            original, output, cancellation, report, changed_data_is_checked
        ):
            return False

    # Okunan uyarı bir daha verilmez; tam denetim belgeleri yeniden açar.
    with (
        pikepdf.open(source) as original,
        pikepdf.open(candidate) as output,
    ):
        return _full_check_finds_new(
            original, output, source, candidate, cancellation, report
        )


class _DiscardingParser(pikepdf.StreamParser):
    def handle_object(self, *_args) -> None:
        pass

    def handle_eof(self) -> None:
        pass


def _is_clean(
    original: pikepdf.Pdf,
    output: pikepdf.Pdf,
    cancellation: CancellationToken,
    report: Callable[[float], None],
    changed_data_is_checked: bool,
) -> bool:
    """Tam denetim bütün görselleri çözer ve bu sırada arayüzü bekletir.
    Kaynaktakiyle aynı olan veri yeni sorun doğurmaz; yalnızca değişen
    veri çözülür. False: karar tam denetime kalır."""
    try:
        if not changed_data_is_checked:
            known = {key for _, key in _streams(original, cancellation)}

            for stream, key in _streams(output, cancellation):
                if key not in known:
                    _decode(stream)

        count = len(output.pages)

        for index, page in enumerate(output.pages, start=1):
            cancellation.raise_if_cancelled()
            report(_QUICK_CHECK_END * index / count)
            page.parse_contents(_DiscardingParser())
    except (*PDF_OBJECT_ERRORS, OSError, SyntaxError):
        return False

    return not output.get_warnings()


def _streams(
    pdf: pikepdf.Pdf,
    cancellation: CancellationToken,
) -> Iterator[tuple[pikepdf.Stream, tuple[bytes, bytes]]]:
    """Belgedeki veriler; anahtar, içeriğin ve kodlamasının özetidir."""
    for item in pdf.objects:
        if not isinstance(item, pikepdf.Stream):
            continue

        cancellation.raise_if_cancelled()
        coding = b" ".join(
            value.unparse(resolved=True)
            for value in (item.get("/Filter"), item.get("/DecodeParms"))
            if value is not None
        )

        yield (
            item,
            (
                hashlib.sha256(item.read_raw_bytes()).digest(),
                _REFERENCE.sub(b"R", coding),
            ),
        )


def _decode(stream: pikepdf.Stream) -> None:
    """Çözülemeyen veri hata yükseltir veya belgeye uyarı ekler."""
    coding = stream.get("/Filter")
    filters = (
        [coding] if coding is None or isinstance(coding, Name) else coding
    )

    if any(str(item) in _OPAQUE_FILTERS for item in filters):
        return

    if single_item(coding) == Name.DCTDecode:
        # Pillow, qpdf'in tersine, çözerken arayüzü bekletmez.
        with JpegImagePlugin.JpegImageFile(
            BytesIO(stream.read_raw_bytes())
        ) as image:
            image.load()
        return

    stream.read_bytes(StreamDecodeLevel.all)


def _full_check_finds_new(
    original: pikepdf.Pdf,
    output: pikepdf.Pdf,
    source: Path,
    candidate: Path,
    cancellation: CancellationToken,
    report: Callable[[float], None],
) -> bool:
    def advance(percent: int) -> None:
        cancellation.raise_if_cancelled()
        report(_QUICK_CHECK_END + (1 - _QUICK_CHECK_END) * percent / 100)

    problems = output.check_pdf_syntax(advance)

    return bool(
        problems
        and _normalized(problems, candidate)
        - _normalized(original.check_pdf_syntax(advance), source)
    )


def _normalized(problems: list[str], path: Path) -> Counter:
    return Counter(
        _NUMBER.sub(
            "N",
            _WARNING_LOCATION.sub("", problem.replace(str(path), "")),
        )
        for problem in problems
    )
