"""Numaranın sayfa içeriğiyle çakışması: denetim, önizleme ve çıktı."""

import shutil

import numpy as np
import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name

from pdf_reme.application.bates.options import (
    BatesFormat,
    BatesOptions,
    BatesPosition,
    BatesStyle,
)
from pdf_reme.application.bates.plan import plan_numbers
from pdf_reme.application.bates.preview import BatesPreviewRequest
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.infrastructure.pdf.bates import overlap_scan
from pdf_reme.infrastructure.pdf.bates import preview as preview_module
from pdf_reme.infrastructure.pdf.bates.overlap_scan import PdfOverlapScan
from pdf_reme.infrastructure.pdf.bates.pipeline import PdfBatesPipeline
from pdf_reme.infrastructure.pdf.bates.preview import PdfBatesPreview
from pdf_reme.infrastructure.pdf.enhancement.page_canvas import PageSkipped

_RIGHT = BatesPosition.BOTTOM_RIGHT
_CENTER = BatesPosition.BOTTOM_CENTER
# Sağ alttaki altbilgi: varsayılan numaranın tam yeri.
_FOOTER = b"0 g 500 28 60 12 re f"


def _save(path, pages):
    """Her sayfa: (içerik, sayfa sözlüğünün ek girdileri)."""
    with pikepdf.new() as pdf:
        for content, entries in pages:
            page = pdf.add_blank_page(page_size=(595, 842))
            page.Contents = pdf.make_stream(content)

            for key, value in entries.items():
                page.obj[f"/{key}"] = value

        pdf.save(path)

    return path


def _numbers(path, options):
    with pikepdf.open(path) as pdf:
        return plan_numbers([len(pdf.pages)], options)[0]


def _scan(path, style=None, scan=None):
    options = BatesOptions(style=style or BatesStyle())

    return (scan or PdfOverlapScan()).scan(
        [(path, _numbers(path, options))], options, CancellationToken()
    )


def _is_overlapping(tmp_path, content, position=_RIGHT, **entries):
    path = _save(tmp_path / "s.pdf", [(content, entries)])
    report = _scan(path, BatesStyle(position))
    assert report.unread == 0

    return report.overlapping == 1


def _annotation(rect, subtype=Name.Widget, **entries):
    return Array(
        [
            Dictionary(
                Type=Name.Annot, Subtype=subtype, Rect=Array(rect), **entries
            )
        ]
    )


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"", False),
        (_FOOTER, True),
        (b"0 g 60 28 60 12 re f", False),
        # Kâğıt rengi ve soluk doku içerik değildir.
        (b"0.96 0.93 0.85 rg 0 0 595 842 re f", False),
        (b"0.97 g 480 0 115 842 re f", False),
        # Koyu zeminli sayfada zemin değil, üstündeki yazı aranır.
        (b"0.1 g 0 0 595 842 re f", False),
        (b"0.1 g 0 0 595 842 re f 1 g 500 28 60 12 re f", True),
        (b"1 0.8 0 rg 500 28 60 12 re f", True),
        # Alt sınırdaki ince çizgi.
        (b"0 g 0 34 595 0.7 re f", True),
    ],
)
def test_page_content_under_the_number_is_found(tmp_path, content, expected):
    assert _is_overlapping(tmp_path, content) is expected


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        # Boş form alanı ekranda görünmez ama doldurulacaktır.
        ({"Annots": _annotation([480, 25, 580, 45])}, True),
        ({"Annots": _annotation([580, 45, 480, 25])}, True),
        ({"Annots": _annotation([480, 25, 580, 45], F=2)}, False),
        ({"Annots": _annotation([80, 25, 180, 45])}, False),
        # Bağlantının kendisi görünmez.
        ({"Annots": _annotation([480, 25, 580, 45], Name.Link)}, False),
        # Bozuk not listesi denetimi durdurmaz.
        ({"Annots": Array([5, Dictionary(Subtype=Name.Widget, Rect=3)])}, False),
    ],
)
def test_form_fields_count_as_content(tmp_path, entries, expected):
    assert _is_overlapping(tmp_path, b"", **entries) is expected


@pytest.mark.parametrize(
    ("entries", "position"),
    [
        # Aynı altbilginin, döndürülen sayfada göründüğü köşe.
        ({"Rotate": 90}, BatesPosition.BOTTOM_LEFT),
        ({"Rotate": 180}, BatesPosition.TOP_LEFT),
        ({"Rotate": 270}, BatesPosition.TOP_RIGHT),
        ({"UserUnit": 1.1}, _RIGHT),
        ({"MediaBox": Array([-200, -300, 595, 842])}, None),
        (
            {
                "MediaBox": Array([-200, -300, 595, 842]),
                "CropBox": Array([0, 0, 595, 842]),
            },
            _RIGHT,
        ),
    ],
)
@pytest.mark.parametrize("is_field", [False, True])
def test_overlap_follows_the_displayed_page(
    tmp_path,
    entries,
    position,
    is_field,
):
    page = (
        (b"", {**entries, "Annots": _annotation([500, 28, 560, 40])})
        if is_field
        else (_FOOTER, entries)
    )
    path = _save(tmp_path / "s.pdf", [page])
    overlapping = {
        item
        for item in BatesPosition
        if _scan(path, BatesStyle(item, margin_x_mm=10)).overlapping
    }

    if position is None:
        assert _RIGHT not in overlapping
    else:
        assert overlapping == {position}


def test_report_counts_and_suggestion(tmp_path):
    path = _save(
        tmp_path / "s.pdf",
        [
            (b"", {}),
            (_FOOTER, {}),
            (_FOOTER + b" 260 28 70 12 re f", {}),
            # Her yeri dolu sayfa.
            (b"0 g " + b" ".join(
                b"%d 0 4 842 re f" % x for x in range(0, 595, 12)
            ), {}),
        ],
    )
    report = _scan(path)

    assert (report.page_count, report.unread) == (4, 0)
    assert (report.overlapping, report.movable) == (3, 2)
    assert report.suggestion is not None
    assert report.suggestion_overlapping == 1


def test_pages_are_drawn_once_until_the_file_changes(tmp_path, monkeypatch):
    path = _save(tmp_path / "s.pdf", [(_FOOTER, {}), (b"", {})])
    opened = []
    real = overlap_scan.open_ink_reader
    monkeypatch.setattr(
        overlap_scan,
        "open_ink_reader",
        lambda source: opened.append(source) or real(source),
    )
    scan = PdfOverlapScan()

    assert _scan(path, scan=scan).overlapping == 1
    assert _scan(path, BatesStyle(_CENTER), scan).overlapping == 0
    assert len(opened) == 1

    _save(path, [(_FOOTER, {}), (_FOOTER, {}), (b"", {})])
    assert _scan(path, scan=scan).overlapping == 2
    assert len(opened) == 2


@pytest.mark.parametrize("kind", ["missing", "corrupt", "encrypted"])
def test_unreadable_document_is_counted_not_raised(tmp_path, kind):
    path = _save(tmp_path / "s.pdf", [(_FOOTER, {}), (b"", {})])
    options = BatesOptions()
    numbers = _numbers(path, options)

    if kind == "missing":
        path.unlink()
    elif kind == "corrupt":
        path.write_bytes(b"%PDF-1.7\nbozuk")
    else:
        with pikepdf.open(path, allow_overwriting_input=True) as pdf:
            pdf.save(path, encryption=pikepdf.Encryption(owner="a", user="b"))

    report = PdfOverlapScan().scan(
        [(path, numbers)], options, CancellationToken()
    )

    assert (report.page_count, report.unread) == (2, 2)
    assert report.overlapping == 0 and report.suggestion is None


def test_scan_can_be_cancelled_and_keeps_what_it_read(tmp_path, monkeypatch):
    path = _save(tmp_path / "s.pdf", [(b"", {})] * 3)
    token = CancellationToken()
    options = BatesOptions()
    drawn = []
    real = overlap_scan.open_ink_reader

    class Reader:
        def __init__(self, source):
            self._context = real(source)

        def __enter__(self):
            read = self._context.__enter__()

            def counted(page, index):
                drawn.append(index)

                if len(drawn) == 2:
                    token.cancel()

                return read(page, index)

            return counted

        def __exit__(self, *error):
            return self._context.__exit__(*error)

    monkeypatch.setattr(overlap_scan, "open_ink_reader", Reader)
    scan = PdfOverlapScan()

    with pytest.raises(CompressionCancelled):
        scan.scan([(path, _numbers(path, options))], options, token)

    assert _scan(path, scan=scan).unread == 0
    assert drawn == [0, 1, 2]


def _number(source, output, style):
    options = BatesOptions(style=style)

    return PdfBatesPipeline().number(
        source, output, _numbers(source, options), options
    )


def _preview(path, page, number, style):
    preview = PdfBatesPreview(path)

    try:
        result = preview.render(
            page, BatesPreviewRequest(number, BatesFormat(), style)
        )
    finally:
        preview.close()

    image = result.image

    return result, np.frombuffer(image.data, np.uint8).reshape(
        image.height, image.width, 3
    ).astype(int)


def _third(before, after):
    """Numaranın sayfanın soldan kaçıncı üçte birinde olduğu."""
    columns = np.nonzero((np.abs(before - after).max(axis=2) > 40).any(axis=0))[0]

    return int(columns.mean() / before.shape[1] * 3)


def test_position_changes_only_with_permission(tmp_path):
    source = _save(tmp_path / "s.pdf", [(b"", {}), (_FOOTER, {})])

    for avoid, moved, expected in (
        (False, 0, (_RIGHT, _RIGHT)),
        (True, 1, (_RIGHT, _CENTER)),
    ):
        style = BatesStyle(avoid_overlap=avoid)
        output = tmp_path / f"{avoid}.pdf"

        assert _number(source, output, style).moved_count == moved

        for page, position in enumerate(expected, 1):
            shown, pixels = _preview(source, page, page, style)
            _, plain = _preview(source, page, None, style)
            _, written = _preview(output, page, None, style)

            assert shown.position is position
            assert shown.overlaps is (page == 2 and not avoid)
            # Ekranda görülen, dosyaya yazılandır.
            assert np.abs(pixels - written).max() <= 4

            if not (page == 2 and not avoid):
                assert _third(plain, written) == (2 if position is _RIGHT else 1)


def test_full_page_keeps_the_chosen_position(tmp_path):
    full = b"0 g " + b" ".join(
        b"%d 0 4 842 re f" % x for x in range(0, 595, 12)
    )
    source = _save(tmp_path / "s.pdf", [(full, {})])
    style = BatesStyle(avoid_overlap=True)

    assert _number(source, tmp_path / "o.pdf", style).moved_count == 0
    shown, _ = _preview(source, 1, 1, style)
    assert shown.position is _RIGHT and shown.overlaps


def test_number_is_visible_when_the_numbered_page_cannot_be_drawn(
    tmp_path, monkeypatch
):
    """Numara bir notun altına gelince sayfa ikinci kez çizilir; bu çizim
    başarısız olursa önizleme numarasız kalmamalı."""
    with pikepdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(595, 842))
        page.obj.Annots = _annotation(
            [480, 20, 580, 60],
            Name.Square,
            AP=Dictionary(
                N=pdf.make_stream(
                    b"",
                    Type=Name.XObject,
                    Subtype=Name.Form,
                    BBox=Array([0, 0, 100, 40]),
                )
            ),
        )
        pdf.save(tmp_path / "s.pdf")

    shutil.copy(tmp_path / "s.pdf", tmp_path / "t.pdf")
    style = BatesStyle()
    _, plain = _preview(tmp_path / "s.pdf", 1, None, style)
    _, expected = _preview(tmp_path / "s.pdf", 1, 1, style)
    calls = []
    real = preview_module.render_first_page

    def failing(pdf, size, annotations=False):
        calls.append(size)

        # 1: sayfa, 2: doluluk, 3: numaralı sayfa.
        if len(calls) == 3:
            raise PageSkipped("çizilemedi")

        return real(pdf, size, annotations=annotations)

    monkeypatch.setattr(preview_module, "render_first_page", failing)
    _, shown = _preview(tmp_path / "t.pdf", 1, 1, style)

    assert len(calls) == 3
    assert np.abs(shown - plain).max() > 200
    assert np.abs(shown - expected).max() <= 40
