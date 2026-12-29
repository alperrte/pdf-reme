"""POC-01 … POC-07: her deneyi çalıştırır, kanıtları `evidence/` altına yazar.

    python research/v2_00/run_poc.py [POC-03 …]

Sonuç, tek tek ölçülen denetimlerden çıkar: biri bile tutmazsa FAIL, hepsi
tutup bilinen bir sınır varsa PARTIAL."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pikepdf
from editing_poc import fixtures
from editing_poc.checks import OutputMismatch, check_text_edit
from editing_poc.docx_export import export_docx
from editing_poc.editing import EditRefused, replace_text, save_edited
from editing_poc.engines import (
    display_box,
    display_boxes,
    display_quads,
    image_difference,
    pypdf_text,
    qt_characters,
    qt_text,
    qt_text_around,
    render_qt,
    render_windows,
    windows_renderer_available,
)
from editing_poc.layout import (
    Box,
    TableCandidate,
    TextBlock,
    find_text,
    page_items,
    text_lines,
)
from editing_poc.matching import match_characters
from editing_poc.reader import Glyph, PageContent, read_page
from editing_poc.workflow import edit_image, edit_text
from PIL import Image
from pypdf import PdfReader

from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.infrastructure.pdf.pdf_page_renderer import open_document

EVIDENCE = Path(__file__).with_name("evidence")
OFFICE = Path("C:/Program Files/LibreOffice/program/soffice.exe")
OFFICE_TIMEOUT_SECONDS = 90
SCALE = 2.0
NEW_TITLE = "PDF-REME Yeni Belge"
_SAME_BASELINE = 0.01
_COLOR_GAP = 64


@dataclass
class Experiment:
    name: str
    checks: dict[str, bool] = field(default_factory=dict)
    measured: dict[str, object] = field(default_factory=dict)
    limits: list[str] = field(default_factory=list)

    @property
    def folder(self) -> Path:
        return EVIDENCE / self.name

    @property
    def status(self) -> str:
        if not self.checks or not all(self.checks.values()):
            return "FAIL"

        return "PARTIAL" if self.limits else "PASS"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def content_of(path: Path, page: int = 0) -> PageContent:
    with pikepdf.open(path) as pdf:
        return read_page(pdf, page)


def boxes_of(path: Path, page: int, text: str, occurrence: int = 0) -> list[Box]:
    with pikepdf.open(path) as pdf:
        glyphs = find_text(read_page(pdf, page).glyphs, text)[occurrence]

        return display_boxes(pdf.pages[page], glyphs)


def compare_images(
    poc: Experiment,
    source: Path,
    edited: Path,
    changed: dict[int, list[Box]],
    drawn: list[Box],
    label: str = "",
) -> None:
    """Aynı ölçekte iki motorla çizer; değişmesi beklenen kutuların dışını
    ve hiç değişmemesi gereken sayfaları denetler. `drawn`: ilk sayfada yeni
    içeriğin görünmesi gereken kutular."""
    with open_document(source) as document:
        sizes = [
            document.pagePointSize(page) for page in range(document.pageCount())
        ]

    renders = {
        "QtPdf": lambda path: [
            render_qt(path, page, SCALE) for page in range(len(sizes))
        ]
    }

    if windows_renderer_available():
        renders["Windows"] = lambda path: render_windows(
            path, round(sizes[0].width() * SCALE)
        )

    for engine, render in renders.items():
        pairs = list(zip(render(source), render(edited), strict=True))

        for page, (before, after) in enumerate(pairs):
            result = image_difference(
                before, after, changed.get(page, []), sizes[page].height()
            )
            key = f"{label}{engine} sayfa {page + 1}"
            poc.measured[f"{key} piksel (içeride, dışarıda)"] = (
                result.changed_inside,
                result.changed_outside,
            )
            poc.checks[f"{key}: beklenen alan dışında fark yok"] = (
                result.changed_outside == 0
            )
            poc.checks[f"{key}: değişmesi gerekiyorsa değişti"] = (
                result.changed_inside > 0
            ) == (page in changed)

            if page in changed:
                prefix = f"{label}{engine}-{page + 1}".replace(" ", "-")
                difference = np.abs(before.astype(np.int16) - after)

                for name, pixels in (
                    ("before", before),
                    ("after", after),
                    ("difference", 255 - difference.astype(np.uint8)),
                ):
                    Image.fromarray(pixels).save(
                        poc.folder / f"{prefix}-{name}.png"
                    )


        poc.checks[f"{label}{engine}: yeni içeriğin her parçası çizildi"] = all(
            _has_drawing(pairs[0][1], box, sizes[0].height()) for box in drawn
        )


def _has_drawing(pixels: np.ndarray, box: Box, page_height: float) -> bool:
    """Kutunun içi tek renk değil."""
    scale = len(pixels) / page_height
    area = pixels[
        int((page_height - box.top) * scale) : int(
            (page_height - box.bottom) * scale
        )
        + 1,
        int(box.left * scale) : int(box.right * scale) + 1,
    ]

    return bool(area.size) and int(np.ptp(area, axis=(0, 1)).max()) > _COLOR_GAP


def reads_everywhere(path: Path, page: int, text: str) -> bool:
    return all(
        text in " ".join(engine(path, page).split())
        for engine in (qt_text, pypdf_text)
    )


def poc_01(poc: Experiment) -> None:
    source = fixtures.build(
        poc.folder / "source.pdf", fixtures.operators_document
    )

    with pikepdf.open(source) as pdf:
        content = read_page(pdf, 0)
        streams = [item.read_bytes() for item in pdf.pages[0].obj.Contents]

    page = content.scopes[()]
    names = {item.operator for item in page.instructions}
    expected = {
        *("Tj", "TJ", "'", '"', "Tf", "Tm", "Td", "TD", "T*", "Tc", "Tw"),
        *("Tz", "Ts", "Tr", "q", "Q", "cm", "Do", "BT", "ET"),
    }
    poc.checks["birden çok akış tek sayfa olarak okunur"] = len(streams) == 2
    poc.checks["istenen işleçlerin tamamı belgede ve tanınıyor"] = (
        expected <= names and not expected & set(content.unknown_operators)
    )
    poc.checks["bilinmeyen işleç ayrıca bildirilir"] = dict(
        content.unknown_operators
    ) == {"XX": 1}
    trace = {}

    for text in ("TJdizisi", "kesme", "cift tirnak", "buyuk", "form metni"):
        glyphs = _run_with_text(content, text)
        show = glyphs[0].show
        scope = content.scopes[show.scope]
        stream, offset = scope.source.stream_position(show.instruction.start)
        length = show.instruction.end - show.instruction.start
        raw = (
            scope.source.data[show.instruction.start : show.instruction.end]
            if show.scope
            else streams[stream][offset : offset + length]
        )
        trace[text] = {
            "form": bool(show.scope),
            "akış": stream + 1,
            "bayt": offset,
            "kaynak": raw.decode("latin-1"),
        }
        letters = text.encode().replace(b" ", b"")
        written = bytes(byte for byte in raw if byte in letters)
        poc.checks[f"{text!r}: gösterilen baytlar bu metni yazıyor"] = (
            letters in written.replace(b" ", b"")
        )

    poc.measured["kaynak izi"] = trace
    poc.measured["işleç sayısı"] = len(page.instructions)

    with pikepdf.open(source) as pdf, open_document(source) as document:
        matches = match_characters(
            pdf.pages[0], content.glyphs, qt_characters(document, 0)
        )

    poc.checks["her harf QtPdf'te aynı yerde aynı harf"] = all(
        match.is_same_text for match in matches
    )


def _run_with_text(content: PageContent, text: str) -> list:
    """Bir işlemin bütün metni `text` olan harfleri."""
    shows: dict = {}

    for glyph in content.glyphs:
        shows.setdefault(glyph.show, []).append(glyph)

    return next(
        glyphs
        for glyphs in shows.values()
        if "".join(glyph.text for glyph in glyphs) == text
    )


GEOMETRIES = {
    "düz": {},
    "CropBox kaymış": {"crop": (50, 100, 560, 800)},
    "90 derece": {"rotation": 90},
    "180 derece": {"rotation": 180},
    "270 derece": {"rotation": 270},
    "270 derece ve CropBox": {"rotation": 270, "crop": (50, 100, 560, 800)},
    "UserUnit 2": {"user_unit": 2.0},
}


def poc_02(poc: Experiment) -> None:
    for name, options in GEOMETRIES.items():
        source = fixtures.build(
            poc.folder / f"{name.replace(' ', '-')}.pdf",
            fixtures.geometry_document(**options),
        )

        with pikepdf.open(source) as pdf, open_document(source) as document:
            content = read_page(pdf, 0)
            page = pdf.pages[0]
            matches = match_characters(
                page, content.glyphs, qt_characters(document, 0)
            )
            same = sum(match.is_same_text for match in matches)
            repeated = find_text(content.glyphs, "tekrar")
            found = []

            for glyphs in repeated:
                first, last = display_quads(page, (glyphs[0], glyphs[-1]))
                found.append(
                    "tekrar" in qt_text_around(document, 0, first, last)
                )

        sources = {glyphs[0].show.instruction.start for glyphs in repeated}
        poc.measured[name] = {
            "eşleşen harf": f"{same}/{len(matches)}",
            "tekrar eden kelimenin geçişi": len(repeated),
            "farklı kaynak işlemi": len(sources),
        }
        poc.checks[f"{name}: her harf aynı yerde aynı harf"] = same == len(
            matches
        )
        poc.checks[f"{name}: her geçiş QtPdf'te kendi yerinde okunur"] = (
            len(found) == 8 and all(found)
        )

    # Doğru geçişin değiştiği, kalanların yerinde kaldığı düzenlemeyle
    # kanıtlanır; `edit_text` öbür harflerden biri oynarsa çıktı üretmez.
    source = poc.folder / "270-derece-ve-CropBox.pdf"
    edited = poc.folder / "third-occurrence.pdf"
    edit_text(source, edited, 0, "tekrar", "BULUNDU", occurrence=2)
    poc.checks["yalnızca üçüncü geçiş değişti"] = (
        len(find_text(content_of(edited).glyphs, "tekrar")) == 7
        and len(find_text(content_of(edited).glyphs, "BULUNDU")) == 1
    )
    poc.limits.append(
        "QtPdf karakter kutularını tam puntoya yuvarlar ve karakter başına "
        "sayfayı yeniden okur; imleç ve seçim geometrisi kendi okuyucumuzdan "
        "gelmelidir."
    )


def poc_03(poc: Experiment) -> None:
    source = fixtures.build(
        poc.folder / "source.pdf", fixtures.replacement_document
    )
    edited = poc.folder / "edited.pdf"
    before_digest = digest(source)
    edit = edit_text(source, edited, 0, fixtures.TITLE, NEW_TITLE, 0)
    before, after = content_of(source), content_of(edited)
    old_title = find_text(before.glyphs, fixtures.TITLE)
    texts = [line.text for line in text_lines(after.glyphs)]

    with pikepdf.open(source) as old, pikepdf.open(edited) as new:
        poc.checks["1 kaynak değişmedi"] = digest(source) == before_digest
        poc.checks["2 çıktı ayrı dosya"] = digest(edited) != before_digest
        poc.checks["3 QtPdf ve pypdf ile açılıyor"] = len(
            {len(old.pages), len(new.pages), _pypdf_pages(edited)}
        ) == 1
        poc.checks["4 yeni metin gerçek metin olarak okunuyor"] = (
            reads_everywhere(edited, 0, NEW_TITLE)
        )
        poc.checks["5 eski başlık içerikten çıktı, ikinci satırdaki durdu"] = (
            len(old_title) == 2
            and len(find_text(after.glyphs, fixtures.TITLE)) == 1
            and qt_text(edited, 0).count(fixtures.TITLE) == 1
        )
        poc.checks["6 ilgisiz satırlar aynı"] = texts[1:] == [
            line.text for line in text_lines(before.glyphs)
        ][1:]
        poc.checks["7 sayfa ölçüleri aynı"] = [
            page.mediabox for page in old.pages
        ] == [page.mediabox for page in new.pages]
        poc.checks["9 öbür sayfanın içeriği bayt bayt aynı"] = (
            old.pages[1].Contents.read_bytes()
            == new.pages[1].Contents.read_bytes()
        )
        poc.checks["10 qpdf yapısal denetimi temiz"] = not new.check_pdf_syntax()
        raw = new.pages[0].Contents.read_bytes()

    poc.checks["düzenlemeyle yeni çizim, görsel veya not eklenmedi"] = (
        len(before.images) == len(after.images)
        and len(before.scopes[()].instructions)
        == len(after.scopes[()].instructions)
    )
    compare_images(
        poc,
        source,
        edited,
        {
            0: boxes_of(source, 0, fixtures.TITLE)
            + boxes_of(edited, 0, NEW_TITLE)
        },
        _letter_boxes(edited, NEW_TITLE),
    )
    poc.measured["düzenleme"] = edit.__dict__
    poc.measured["yeni içerik akışının başlığı"] = raw.splitlines()[1].decode(
        "latin-1"
    )
    poc.measured["SHA-256 (kaynak, çıktı)"] = before_digest, digest(edited)


def _pypdf_pages(path: Path) -> int:
    return len(PdfReader(path).pages)


FONT_KINDS = {
    "core": "gömülü olmayan Helvetica, WinAnsi",
    "truetype": "tam gömülü Type0/CID",
    "subset": "alt küme gömülü Type0/CID",
    "serif": "alt küme gömülü serif",
}
# Belgede kullanılmış harflerin başka bir dizilişi.
_KNOWN_LETTERS = "eTslrap"
# Metin -> özgün fontun korunması beklenen durumlar. Alt küme
# fontlarda harflerin kimliğini ToUnicode'dan başka kanıtlayan bir şey yok.
FONT_TEXTS = {
    _KNOWN_LETTERS: {"core", "truetype"},
    "Çığ, Şişli, ıİ, Öğrenci": {"truetype"},
    fixtures.TURKISH: set(),
    "ofis fiyatı": {"truetype"},
}


def poc_04(poc: Experiment) -> None:
    fonts = {}

    for kind in FONT_KINDS:
        source = fixtures.build(
            poc.folder / f"{kind}.pdf", fixtures.font_document(kind)
        )

        for number, (text, keeps) in enumerate(FONT_TEXTS.items(), 1):
            edited = poc.folder / f"{kind}-{number}.pdf"
            edit = edit_text(source, edited, 0, fixtures.ORIGINAL_TEXT, text, 0)
            name = f"{kind}, {text!r}"
            fonts[name] = edit.substitute_fonts or edit.old_font
            poc.checks[f"{name}: iki motor da aynı Unicode'u okuyor"] = (
                reads_everywhere(edited, 0, text)
            )
            poc.checks[f"{name}: font değişimi doğru bildirildi"] = (
                not edit.substitute_fonts
            ) == (kind in keeps)

        compare_images(
            poc,
            source,
            poc.folder / f"{kind}-3.pdf",
            {
                0: _line_boxes(source, fixtures.ORIGINAL_TEXT)
                + _line_boxes(poc.folder / f"{kind}-3.pdf", fixtures.TURKISH)
            },
            _letter_boxes(poc.folder / f"{kind}-3.pdf", fixtures.TURKISH),
            f"{kind} ",
        )

    source = poc.folder / "subset.pdf"
    decomposed = poc.folder / "decomposed.pdf"
    edit_text(
        source,
        decomposed,
        0,
        fixtures.ORIGINAL_TEXT,
        unicodedata.normalize("NFD", "Çığ Öğrenci"),
        0,
    )
    poc.checks["ayrışık yazılan metin birleşik kaydedilir"] = reads_everywhere(
        decomposed, 0, "Çığ Öğrenci"
    )

    for text, reason in (("سلام", "complex_script"), ("🙂", "unsupported_character")):
        poc.checks[f"{text}: yazılamayan metin reddedilir"] = (
            _refusal(source, poc.folder / "refused.pdf", text) == reason
        )

    poc.measured["kullanılan font"] = fonts
    poc.limits += [
        (
            "Harflerin kimliğini yalnızca ToUnicode söylüyorsa özgün font "
            "kullanılmaz; metnin tamamı yedek fontla yazılır."
        ),
        (
            "Alt küme fontta olmayan harf için metnin tamamı yedek fontla "
            "yazılır; özgün yazı tipinin görünümü korunmaz."
        ),
        "Karmaşık yazı sistemleri ve birleşik harfler reddedilir.",
        "Eğik (italic) yedek font yok.",
    ]


def _letter_boxes(path: Path, text: str) -> list[Box]:
    with pikepdf.open(path) as pdf:
        glyphs = find_text(read_page(pdf, 0).glyphs, text)[0]

        return display_boxes(
            pdf.pages[0], [glyph for glyph in glyphs if not glyph.text.isspace()]
        )


def _line_boxes(path: Path, text: str) -> list[Box]:
    """Metnin bulunduğu satırın tamamı: devamı bilerek kayar."""
    with pikepdf.open(path) as pdf:
        content = read_page(pdf, 0)
        baseline = find_text(content.glyphs, text)[0][0].origin[1]

        return display_boxes(
            pdf.pages[0],
            [
                glyph
                for glyph in content.glyphs
                if abs(glyph.origin[1] - baseline) < _SAME_BASELINE
            ],
        )


def _refusal(source: Path, output: Path, text: str) -> str:
    try:
        edit_text(source, output, 0, fixtures.ORIGINAL_TEXT, text, 0)
    except EditRefused as error:
        return error.reason if not output.exists() else "çıktı oluştu"

    return ""


def poc_05(poc: Experiment) -> None:
    source = fixtures.build(poc.folder / "source.pdf", fixtures.image_document)
    before_digest = digest(source)
    images = content_of(source).images
    second_page = content_of(source, 1).images
    poc.measured["sayfa 1: kullanım / kaynak nesne"] = (
        len(images),
        len({item.resource for item in images}),
    )
    poc.checks["dört kullanım tek kaynağı paylaşıyor"] = (
        len(images) == 4
        and len({item.resource for item in [*images, *second_page]}) == 1
    )
    # Sayfadaki ikinci kullanım; üçüncüsü iç içe iki formun içinde.
    edits: dict[str, tuple[int, dict]] = {
        "replaced": (1, {"image": _red_image}),
        "in-form": (2, {"image": _red_image}),
        "moved": (1, {"move": (1, 0, 0, 1, 40, -100)}),
        "resized": (1, {"move": (0.5, 0, 0, 0.5, 150, 300)}),
        "deleted": (0, {}),
    }

    for name, (occurrence, change) in edits.items():
        edited = poc.folder / f"{name}.pdf"
        edit_image(source, edited, 0, occurrence, **change)
        after = content_of(edited).images
        old_uses, new_uses = _drawn(source), _drawn(edited)
        chosen = old_uses.pop(occurrence)
        is_changed = name == "deleted" or new_uses.pop(occurrence) != chosen
        poc.checks[f"{name}: yalnızca seçilen kullanım değişti"] = (
            is_changed
            and new_uses == old_uses
            and _drawn(edited, 1) == _drawn(source, 1)
        )
        quads = [images[occurrence].quad]

        if name != "deleted":
            quads.append(after[occurrence].quad)

        with pikepdf.open(source) as pdf:
            boxes = [_quad_box(pdf.pages[0], quad) for quad in quads]

        compare_images(poc, source, edited, {0: boxes}, boxes[1:], f"{name} ")

    edited = poc.folder / "form-text.pdf"
    edit_text(source, edited, 0, "ortak form", "tek form", occurrence=1)
    poc.checks["ortak formda yalnızca ikinci kullanımın metni değişti"] = (
        len(find_text(content_of(edited).glyphs, "ortak form")) == 1
        and "ortak form" in qt_text(edited, 1)
    )
    poc.checks["kaynak değişmedi"] = digest(source) == before_digest
    poc.limits.append(
        "Etkin kırpma yolu taşınan görselle birlikte taşınmaz."
    )


def _drawn(path: Path, page: int = 0) -> list[tuple[tuple, bytes]]:
    """Çizilen her görselin yeri ve verisi."""
    with pikepdf.open(path) as pdf:
        return [
            (item.quad, pdf.get_object(item.resource).read_raw_bytes())
            for item in read_page(pdf, page).images
        ]


def _red_image(pdf: pikepdf.Pdf) -> pikepdf.Stream:
    return fixtures.checker_image(pdf, (220, 60, 20))


def _quad_box(page: pikepdf.Page, quad) -> Box:
    return display_box(page, quad)


def poc_06(poc: Experiment) -> None:
    source = fixtures.build(poc.folder / "source.pdf", fixtures.layout_document)
    contents = [content_of(source, page) for page in range(3)]
    pages = [page_items(item.lines, item.glyphs) for item in contents]
    texts = [
        [item.text for item in page if isinstance(item, TextBlock)]
        for page in pages
    ]
    tables = [item for item in pages[2] if isinstance(item, TableCandidate)]
    paragraphs = ["\n".join(lines) for lines in fixtures.PARAGRAPHS]
    columns = ["\n".join(lines) for lines in fixtures.COLUMNS]
    poc.checks["tek sütun: paragraflar ve okuma sırası"] = texts[0] == [
        "Tek Sutunlu Baslik",
        *paragraphs,
    ]
    poc.checks["iki sütun: önce sol, sonra sağ"] = texts[1] == [
        "Iki Sutunlu Baslik",
        *columns,
    ]
    poc.checks["çizgili tablo hücreleriyle bulundu"] = [
        table.cells for table in tables
    ] == [fixtures.TABLE]
    poc.checks["her kelimenin kaynak işlemi biliniyor"] = all(
        word.encode() in _source_bytes(content, glyph)
        for content in contents
        for line in text_lines(content.glyphs)
        for word, glyphs in line.words
        for glyph in glyphs
    )
    poc.measured["okuma sırası"] = texts
    document = poc.folder / "export.docx"
    document.unlink(missing_ok=True)
    export_docx(document, pages)

    if OFFICE.is_file():
        converted = _office_pdf(document, poc.folder)
        read = " ".join(
            " ".join(
                qt_text(converted, page) for page in range(_pypdf_pages(converted))
            ).split()
        )
        wanted = [
            [text.replace("\n", " ") for text in page] for page in texts
        ]
        cells = [cell for row in fixtures.TABLE for cell in row]
        # Tablo sayfası sıraya girmez: "5" gibi hücreler başka metinde geçer.
        places = [read.find(text) for page in wanted[:2] for text in page]
        poc.checks["LibreOffice DOCX'i açtı, metin eksiksiz"] = all(
            text in read for page in [*wanted, cells] for text in page
        )
        poc.checks["LibreOffice çıktısında sıra aynı"] = places == sorted(places)
    else:
        poc.limits.append(
            "LibreOffice bulunamadı; DOCX'in açıldığı NOT VERIFIED."
        )

    poc.limits += [
        (
            "Yalnızca iki yapay düzen ve çizgili tablo sınandı; gerçek "
            "belgelerde okuma sırası doğruluğu NOT VERIFIED."
        ),
        "DOCX bir düzen kanıtıdır; Word dönüştürme özelliği değildir.",
    ]


def _source_bytes(content: PageContent, glyph: Glyph) -> bytes:
    """Harfi üreten işlemin, içerik akışındaki baytları."""
    item = glyph.show.instruction

    return content.scopes[glyph.show.scope].source.data[item.start : item.end]


def _office_pdf(document: Path, folder: Path) -> Path:
    # Ayrı profil: kullanıcının LibreOffice ayarlarına dokunulmaz.
    with tempfile.TemporaryDirectory(prefix="pdf-reme-v2-") as profile:
        subprocess.run(
            [
                str(OFFICE),
                f"-env:UserInstallation={Path(profile).as_uri()}",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(folder),
                str(document),
            ],
            check=True,
            capture_output=True,
            timeout=OFFICE_TIMEOUT_SECONDS,
        )

    return folder / f"{document.stem}.pdf"


EXPECTED_REFUSALS = {
    "encrypted": "source_encrypted",
    "signed": "source_signed",
    "scanned": "empty_selection",
    "ocr_layer": "invisible_text",
    "invisible_text": "invisible_text",
    "clipping_text": "clipping_text",
    "type3_font": "type3_font",
    "missing_tounicode": "unknown_character",
    "conflicting_unicode": "conflicting_unicode",
    "damaged_font": "unreadable_font",
    # Kaynağı olmayan font: işlem yorumlanamaz, bütün sayfa reddedilir.
    "missing_font": "damaged_content",
    "actual_text": "actual_text",
    "damaged_content": "damaged_content",
    "cyclic_form": "cyclic_form",
    "form_bomb": "limit_exceeded",
    "huge_content": "limit_exceeded",
}


def poc_07(poc: Experiment) -> None:
    detected = {}

    for name in fixtures.UNSUPPORTED:
        source = fixtures.build_unsupported(name, poc.folder / f"{name}.pdf")
        before = digest(source)
        output = poc.folder / f"{name}-edited.pdf"
        detected[name] = refusal_of_any_text(source, output)
        poc.checks[f"{name}: doğru nedenle reddedildi, çıktı yok"] = (
            detected[name] == EXPECTED_REFUSALS[name]
            and not output.exists()
            and digest(source) == before
        )

    poc.measured["algılanan neden"] = detected
    # Büyük belge kanıt klasöründe tutulmaz.
    (poc.folder / "huge_content.pdf").unlink()
    source = fixtures.build(poc.folder / "annotated.pdf", fixtures.ANNOTATED)
    edited = poc.folder / "annotated-edited.pdf"
    edit_text(source, edited, 0, fixtures.ORIGINAL_TEXT, "Test Alper", 0)

    with pikepdf.open(source) as old, pikepdf.open(edited) as new:
        poc.checks["not ve form alanı olan sayfada düzenleme onları korur"] = (
            _annotations(old) == _annotations(new) != []
            and ("/AcroForm" in old.Root) == ("/AcroForm" in new.Root)
        )


def refusal_of_any_text(source: Path, output: Path) -> str:
    """Metni okunamayan sayfada bulunabilen ilk harfler seçilir."""
    before: PageContent
    selection: tuple

    def change(pdf: pikepdf.Pdf) -> None:
        nonlocal before, selection
        before = read_page(pdf, 0)
        found = find_text(before.glyphs, fixtures.ORIGINAL_TEXT)
        selection = found[0] if found else tuple(before.glyphs[:3])
        replace_text(pdf, before, selection, "Yeni")

    try:
        save_edited(
            source,
            output,
            change,
            lambda path: check_text_edit(
                source, path, 0, before, selection, "Yeni"
            ),
        )
    except EditRefused as error:
        return error.reason
    except CompressionError as error:
        return error.reason.value
    except OutputMismatch as error:
        return f"denetim: {error}"

    return ""


def _annotations(pdf: pikepdf.Pdf) -> list[tuple[str, str]]:
    return [
        (str(item.Subtype), str(item.Rect)) for item in pdf.pages[0].Annots
    ]


EXPERIMENTS: dict[str, Callable[[Experiment], None]] = {
    "POC-01": poc_01,
    "POC-02": poc_02,
    "POC-03": poc_03,
    "POC-04": poc_04,
    "POC-05": poc_05,
    "POC-06": poc_06,
    "POC-07": poc_07,
}


def _reset(folder: Path) -> None:
    """Deneyin klasörünü boşaltır. Bağlantı izlenmez: silme, başka bir
    klasöre taşabilir."""
    for path in (EVIDENCE, folder):
        if path.is_symlink() or path.is_junction():
            raise OSError(f"kanıt klasörü bir bağlantı: {path}")

    if folder.exists():
        shutil.rmtree(folder)

    folder.mkdir(parents=True)


def run(name: str) -> dict:
    # Ad, silinecek klasörü belirler; önce o doğrulanır.
    if name not in EXPERIMENTS:
        raise ValueError(f"bilinmeyen deney: {name}")

    poc = Experiment(name)
    _reset(poc.folder)
    EXPERIMENTS[name](poc)

    return {
        "status": poc.status,
        "failed": [key for key, passed in poc.checks.items() if not passed],
        "checks": poc.checks,
        "measured": poc.measured,
        "limits": poc.limits,
    }


def main(names: list[str]) -> int:
    # Yinelenen ad, aynı klasörü iki süreçte birden silerdi.
    names = list(dict.fromkeys(names or EXPERIMENTS))

    if unknown := set(names) - set(EXPERIMENTS):
        print("bilinmeyen deney:", *sorted(unknown))
        print("geçerli adlar:", *EXPERIMENTS)

        return 2

    with ProcessPoolExecutor(len(EXPERIMENTS)) as pool:
        results = dict(zip(names, pool.map(run, names)))

    for name, result in results.items():
        (EVIDENCE / name / "results.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
        )

    for name, result in results.items():
        print(name, result["status"], f"{len(result['checks'])} denetim")

        for check in result["failed"]:
            print("   tutmadı:", check)

    return int(any(item["status"] == "FAIL" for item in results.values()))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
