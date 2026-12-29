"""Bates numaralandırma: sentetik PDF'ten yayınlanmış çıktıya."""

import hashlib
import re
import time
import zlib
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, String
from PySide6.QtPdf import QPdfDocument

from pdf_reme.application.bates.errors import BatesError, BatesErrorReason
from pdf_reme.application.bates.options import (
    WHITE,
    BatesFont,
    BatesFormat,
    BatesOptions,
    BatesPosition,
    BatesStyle,
    PageScope,
)
from pdf_reme.application.bates.plan import plan_numbers
from pdf_reme.application.bates.preview import BatesPreviewRequest
from pdf_reme.application.bates.progress import BatesStage
from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.application.use_cases.number_pdfs import (
    BatesSource,
    NumberPdfsUseCase,
)
from pdf_reme.infrastructure.pdf import syntax_check
from pdf_reme.infrastructure.pdf.bates.output_check import check_output
from pdf_reme.infrastructure.pdf.bates.pipeline import PdfBatesPipeline
from pdf_reme.infrastructure.pdf.bates.preview import PdfBatesPreview
from pdf_reme.infrastructure.pdf.bates.stamp import PageStamper

A4 = (0, 0, 595, 842)
_BODY = b"BT /F1 24 Tf 72 400 Td (Govde metni) Tj ET"


def _page(pdf, *, box=A4, content=_BODY, **entries):
    font = Dictionary(
        Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica
    )

    return pikepdf.Page(
        pdf.make_indirect(
            Dictionary(
                Type=Name.Page,
                MediaBox=Array(box),
                Resources=Dictionary(Font=Dictionary(F1=font)),
                Contents=pdf.make_stream(content),
                **entries,
            )
        )
    )


def _save(path, pages, **options):
    with pikepdf.new() as pdf:
        for values in pages:
            pdf.pages.append(_page(pdf, **values))

        pdf.save(path, **options)

    return path


def _number(source, output, options, *args):
    with pikepdf.open(source) as pdf:
        numbers = plan_numbers([len(pdf.pages)], options)[0]

    return PdfBatesPipeline().number(source, output, numbers, options, *args)


def _texts(path):
    document = QPdfDocument()
    document.load(str(path))

    try:
        return [
            document.getAllText(index).text()
            for index in range(document.pageCount())
        ]
    finally:
        document.close()


def _pixels(path, page, request=None):
    preview = PdfBatesPreview(path)

    try:
        image = preview.render(
            page, request or BatesPreviewRequest(None, BatesFormat(), BatesStyle())
        ).image
    finally:
        preview.close()

    return np.frombuffer(image.data, np.uint8).reshape(
        image.height, image.width, 3
    )


def _marked_area(before, after):
    """Değişen piksellerin yeri: sayfaya oranla (sol, üst, sağ, alt)."""
    changed = np.abs(before.astype(int) - after).max(axis=2) > 40
    rows, columns = np.nonzero(changed)
    height, width = changed.shape

    return (
        columns.min() / width,
        rows.min() / height,
        columns.max() / width,
        rows.max() / height,
    )


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.mark.parametrize("position", BatesPosition)
def test_position_is_right_on_every_kind_of_page(tmp_path, position):
    """Dik, yatay, döndürülmüş, CropBox'lı ve UserUnit'li sayfalar."""
    source = _save(
        tmp_path / "s.pdf",
        [
            {},
            {"box": (0, 0, 842, 595)},
            {"Rotate": 90},
            {"Rotate": 180},
            {"Rotate": 270},
            {"box": (-100, 50, 700, 900), "CropBox": Array([0, 100, 500, 700])},
            {"UserUnit": 2},
        ],
    )
    output = tmp_path / "o.pdf"
    options = BatesOptions(
        BatesFormat("ZETA-"), BatesStyle(position, font_size=12)
    )
    _number(source, output, options)
    vertical, horizontal = position.value.split("_")

    for page in range(1, 8):
        left, top, right, bottom = _marked_area(
            _pixels(source, page), _pixels(output, page)
        )
        # Yazı dik durur: her görünümde eni boyundan büyüktür.
        assert right - left > bottom - top
        assert {
            "left": right < 0.5,
            "center": left + right == pytest.approx(1, abs=0.03),
            "right": left > 0.5,
        }[horizontal]
        assert {
            "top": bottom < 0.12,
            "middle": top + bottom == pytest.approx(1, abs=0.03),
            "bottom": top > 0.88,
        }[vertical]


def test_numbers_are_selectable_text_with_turkish_letters(tmp_path):
    source = _save(tmp_path / "s.pdf", [{}] * 5)
    before = _sha(source)

    for font in BatesFont:
        output = tmp_path / f"{font.value}.pdf"
        outcome = _number(
            source,
            output,
            BatesOptions(
                BatesFormat("ÇĞİÖŞÜ çğıöşü-", "-Şti.", 4),
                BatesStyle(font=font, bold=True, background=WHITE, opacity=60),
                start=98,
                step=2,
                scope=PageScope.CUSTOM,
                pages=frozenset({2, 3, 5}),
            ),
        )
        texts = _texts(output)

        assert "ÇĞİÖŞÜ çğıöşü-0098-Şti." in texts[1]
        assert "ÇĞİÖŞÜ çğıöşü-0100-Şti." in texts[2]
        assert "ÇĞİÖŞÜ çğıöşü-0102-Şti." in texts[4]
        assert "Şti" not in texts[0] + texts[3]
        assert all("Govde metni" in text for text in texts)
        assert (outcome.numbered_count, outcome.page_count) == (3, 5)
        assert outcome.first_text == "ÇĞİÖŞÜ çğıöşü-0098-Şti."
        assert outcome.last_text == "ÇĞİÖŞÜ çğıöşü-0102-Şti."

    assert _sha(source) == before


def test_document_structure_is_preserved(tmp_path):
    source, output = tmp_path / "s.pdf", tmp_path / "o.pdf"

    with pikepdf.new() as pdf:
        for _ in range(2):
            pdf.pages.append(_page(pdf))

        link = Dictionary(
            Type=Name.Annot,
            Subtype=Name.Link,
            Rect=Array([10, 10, 60, 30]),
            A=Dictionary(S=Name.URI, URI=String("https://example.org")),
        )
        field = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Widget,
                FT=Name.Tx,
                T=String("ad"),
                V=String("Değer"),
                Rect=Array([100, 100, 200, 120]),
            )
        )
        pdf.pages[0].obj.Annots = Array([link, field])
        pdf.Root.AcroForm = Dictionary(Fields=Array([field]))

        with pdf.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("Bölüm", 1))

        pdf.docinfo["/Title"] = "Başlık"
        pdf.save(source)

    _number(source, output, BatesOptions())

    with pikepdf.open(output) as pdf:
        annotations = pdf.pages[0].obj.Annots
        assert str(annotations[0].A.URI) == "https://example.org"
        assert str(annotations[1].V) == "Değer"
        assert len(pdf.Root.AcroForm.Fields) == 1
        assert str(pdf.docinfo["/Title"]) == "Başlık"

        with pdf.open_outline() as outline:
            assert [item.title for item in outline.root] == ["Bölüm"]


def test_shared_objects_do_not_leak_numbers_to_other_pages(tmp_path):
    """Sayfalar içerik ve kaynak sözlüğünü paylaşır; aynı sayfa nesnesi
    ağaca iki kez eklenmiş olsa da her biri kendi numarasını alır."""
    source, output = tmp_path / "s.pdf", tmp_path / "o.pdf"

    with pikepdf.new() as pdf:
        for _ in range(3):
            pdf.pages.append(_page(pdf))

        first = pdf.pages[0].obj
        first.Resources = pdf.make_indirect(first.Resources)

        for page in pdf.pages:
            page.obj.Contents = first.Contents
            page.obj.Resources = first.Resources

        kids = pdf.Root.Pages.Kids
        pdf.Root.Pages.Kids = Array([*kids, first])
        pdf.Root.Pages.Count = 4
        pdf.save(source)

    _number(
        source,
        output,
        BatesOptions(
            scope=PageScope.CUSTOM, pages=frozenset({1, 3, 4}), start=111111
        ),
    )
    numbers = [re.findall(r"\d{6}", text) for text in _texts(output)]

    assert numbers == [["111111"], [], ["111112"], ["111113"]]


@pytest.mark.parametrize(
    "content",
    [
        # Geri alınmayan dönüşüm.
        b"0.2 0 0 0.2 300 300 cm 0 0 100 100 re f",
        b"q 0.2 0 0 0.2 300 300 cm q 0 0 100 100 re f",
        # Karşılığı olmayan "Q".
        b"Q Q 0.5 0 0 0.5 300 300 cm 0 0 100 100 re f Q",
        b"",
    ],
)
def test_page_content_does_not_move_the_number(tmp_path, content):
    clean = _save(tmp_path / "clean.pdf", [{"content": b"n"}])
    source = _save(tmp_path / "s.pdf", [{"content": content}])
    areas = []

    for path in (clean, source):
        output = tmp_path / f"{path.stem}-out.pdf"
        _number(path, output, BatesOptions())
        areas.append(_marked_area(_pixels(path, 1), _pixels(output, 1)))

    assert areas[1] == pytest.approx(areas[0], abs=0.002)


def test_preview_matches_output(tmp_path):
    """Kutular ve dönüş üst düğümden miras; numaranın altında bir not."""
    source, output = tmp_path / "s.pdf", tmp_path / "o.pdf"

    with pikepdf.new() as pdf:
        for _ in range(2):
            pdf.pages.append(_page(pdf))

        appearance = pdf.make_stream(
            b"1 1 0 rg 0 0 200 60 re f",
            Type=Name.XObject,
            Subtype=Name.Form,
            BBox=Array([0, 0, 200, 60]),
        )
        pdf.pages[1].obj.Annots = Array(
            [
                Dictionary(
                    Type=Name.Annot,
                    Subtype=Name.Square,
                    Rect=Array([20, 20, 120, 60]),
                    AP=Dictionary(N=appearance),
                )
            ]
        )

        for page in pdf.pages:
            del page.obj.MediaBox

        pdf.Root.Pages.MediaBox = Array([0, 0, 595, 700])
        pdf.Root.Pages.CropBox = Array([0, 10, 500, 690])
        pdf.Root.Pages.Rotate = 90
        pdf.save(source)

    style = BatesStyle(
        BatesPosition.TOP_LEFT, font_size=20, color=(200, 0, 0), opacity=70
    )
    options = BatesOptions(BatesFormat("ZETA-"), style)
    _number(source, output, options)

    for page in (1, 2):
        shown = _pixels(
            source, page, BatesPreviewRequest(page, options.format, style)
        ).astype(int)
        assert np.abs(shown - _pixels(output, page)).max() <= 4
        assert np.abs(shown - _pixels(source, page)).max() > 40


def test_unsupported_character_and_existing_target(tmp_path):
    source, output = _save(tmp_path / "s.pdf", [{}]), tmp_path / "o.pdf"

    with pytest.raises(BatesError) as error:
        _number(source, output, BatesOptions(BatesFormat("😀-")))

    assert error.value.reason == BatesErrorReason.UNSUPPORTED_CHARACTER
    assert not output.exists()
    output.write_bytes(b"kullanicinin dosyasi")

    with pytest.raises(FileExistsError):
        _number(source, output, BatesOptions())

    assert output.read_bytes() == b"kullanicinin dosyasi"


@pytest.mark.parametrize("kind", ["encrypted", "signed", "corrupt", "changed"])
def test_unsafe_sources_are_rejected(tmp_path, kind):
    source, output = tmp_path / "s.pdf", tmp_path / "o.pdf"
    numbers = plan_numbers([1], BatesOptions())[0]

    if kind == "encrypted":
        _save(source, [{}], encryption=pikepdf.Encryption(owner="a", user="b"))
    elif kind == "corrupt":
        source.write_bytes(b"%PDF-1.7\nbozuk")
    elif kind == "changed":
        # Listeye eklendiğinde bir sayfaydı.
        _save(source, [{}, {}])
    else:
        with pikepdf.new() as pdf:
            pdf.pages.append(_page(pdf))
            signature = pdf.make_indirect(
                Dictionary(
                    Type=Name.Sig,
                    Filter=Name("/Adobe.PPKLite"),
                    ByteRange=Array([0, 10, 20, 10]),
                    Contents=String("x"),
                )
            )
            field = pdf.make_indirect(
                Dictionary(FT=Name.Sig, T=String("imza"), V=signature)
            )
            pdf.Root.AcroForm = Dictionary(Fields=Array([field]), SigFlags=3)
            pdf.save(source)

    before = _sha(source)

    with pytest.raises(CompressionError) as error:
        PdfBatesPipeline().number(source, output, numbers, BatesOptions())

    assert error.value.reason == {
        "encrypted": CompressionErrorReason.SOURCE_ENCRYPTED,
        "signed": CompressionErrorReason.SOURCE_SIGNED,
        "corrupt": CompressionErrorReason.SOURCE_CORRUPT,
        "changed": CompressionErrorReason.SOURCE_CHANGED,
    }[kind]
    assert not output.exists() and _sha(source) == before


def _with_image(path, **size):
    """Tek görselli sayfa; `size` içindeki None, anahtarı siler."""
    with pikepdf.new() as pdf:
        page = _page(pdf, content=b"q 90 0 0 90 72 600 cm /Im Do Q")
        image = pdf.make_stream(
            b"\x80" * 64,
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=8,
            Height=8,
            ColorSpace=Name.DeviceGray,
            BitsPerComponent=8,
        )

        for key, value in size.items():
            if value is None:
                del image[f"/{key}"]
            else:
                image[f"/{key}"] = value

        page.obj.Resources.XObject = Dictionary(Im=image)
        pdf.pages.append(page)
        pdf.save(path)

    return path


@pytest.mark.parametrize("key", ["Width", "Height"])
@pytest.mark.parametrize(
    "value",
    [None, Name("/Sekiz"), True, Decimal("7.5"), 0, -8],
    ids=["missing", "name", "bool", "fraction", "zero", "negative"],
)
def test_image_without_a_valid_size_is_refused(tmp_path, key, value):
    source, output = tmp_path / "s.pdf", tmp_path / "o.pdf"
    before = _sha(_with_image(source, **{key: value}))

    with pytest.raises(CompressionError) as error:
        _number(source, output, BatesOptions())

    assert error.value.reason == CompressionErrorReason.SOURCE_CORRUPT
    assert not output.exists() and _sha(source) == before


def test_whole_size_written_as_a_fraction_is_accepted(tmp_path):
    source = _with_image(tmp_path / "s.pdf", Width=Decimal("8.0"))
    output = tmp_path / "o.pdf"
    _number(source, output, BatesOptions())

    assert "000001" in _texts(output)[0]


@pytest.mark.parametrize("size", [{"Width": None}, {"Height": 0}, {"Width": 4}])
def test_image_size_damaged_in_the_output_is_rejected(tmp_path, size):
    """Kaynağı sağlam olan görselin çıktıdaki hasarı kaynağa yazılmaz."""
    source = _with_image(tmp_path / "s.pdf")
    candidate = _with_image(tmp_path / "c.pdf", **size)

    with pytest.raises(BatesError) as error:
        check_output(
            source, candidate, {}, CancellationToken(), lambda ratio: None
        )

    assert error.value.reason == BatesErrorReason.OUTPUT_INVALID


@pytest.mark.parametrize("damage", ["content", "number", "box"])
def test_damaged_output_is_rejected(tmp_path, damage):
    source, candidate = _save(tmp_path / "s.pdf", [{}]), tmp_path / "c.pdf"

    with pikepdf.open(source) as pdf:
        stamper = PageStamper(pdf, BatesStyle(), BatesFormat())
        stamped = {0: stamper.stamp(pdf.pages[0], "000001")}
        page = pdf.pages[0].obj

        if damage == "content":
            page.Contents[1] = pdf.make_stream(b"BT ET")
        elif damage == "box":
            page.MediaBox = Array([0, 0, 595, 800])
        else:
            # Yazı tipi yok: numara yazılmış görünür ama okunamaz.
            del page.Resources.Font["/BatesFont"]

        pdf.save(candidate)

    with pytest.raises(BatesError) as error:
        check_output(
            source, candidate, stamped, CancellationToken(), lambda ratio: None
        )

    assert error.value.reason == BatesErrorReason.OUTPUT_INVALID


@pytest.mark.parametrize("damage", ["stream", "structure"])
@pytest.mark.parametrize("damaged_source", [False, True])
def test_only_new_syntax_problems_are_rejected(
    tmp_path, caplog, damage, damaged_source
):
    def write(path, damaged):
        with pikepdf.new() as pdf:
            pdf.add_blank_page()
            stream = pdf.make_stream(b"veri")

            if damaged and damage == "stream":
                stream.write(b"bozuk veri", filter=Name.FlateDecode)

            pdf.Root.PieceInfo = Dictionary(X=pdf.make_indirect(stream))
            pdf.save(path)

        if damaged and damage == "structure":
            data = path.read_bytes()
            path.write_bytes(data.replace(b"startxref\n", b"startxref\n9"))

    source, candidate = tmp_path / "s.pdf", tmp_path / "c.pdf"
    write(source, damaged_source)
    write(candidate, True)

    if damaged_source:
        _check_unnumbered(source, candidate)
    else:
        with pytest.raises(BatesError):
            _check_unnumbered(source, candidate)

        assert "sözdizimi" in caplog.text


def _save_with_stream(path, data, coding):
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        stream = pdf.make_stream(b"")
        stream.write(data, filter=coding)
        stream.Filter = pdf.make_indirect(coding)
        pdf.Root.PieceInfo = Dictionary(X=pdf.make_indirect(stream))
        pdf.save(path)


def _check_unnumbered(source, candidate):
    check_output(
        source, candidate, {}, CancellationToken(), lambda ratio: None
    )


def test_unchanged_data_is_not_decoded_again(tmp_path, monkeypatch):
    """Çözülseydi bozuk JPEG tam denetimi başlatırdı."""
    source, candidate = tmp_path / "s.pdf", tmp_path / "c.pdf"

    for path in (source, candidate):
        _save_with_stream(path, b"bozuk jpeg", Name.DCTDecode)

    monkeypatch.setattr(
        syntax_check,
        "_full_check_finds_new",
        lambda *args: pytest.fail("tam denetim çalıştı"),
    )

    _check_unnumbered(source, candidate)


def test_changed_indirect_filter_is_rejected(tmp_path):
    source, candidate = tmp_path / "s.pdf", tmp_path / "c.pdf"
    data = zlib.compress(b"veri" * 100)
    _save_with_stream(source, data, Name.FlateDecode)
    _save_with_stream(candidate, data, Name.ASCII85Decode)

    with pytest.raises(BatesError):
        _check_unnumbered(source, candidate)


class _Repository:
    def __init__(self, fail_at=None):
        self.documents = []
        self._fail_at = fail_at

    def add(self, document):
        if len(self.documents) == self._fail_at:
            raise RuntimeError("kayıt")

        self.documents.append(document)

        return document


def _use_case(tmp_path, repository):
    paths = SimpleNamespace(generated_dir=tmp_path / "generated")

    return NumberPdfsUseCase(repository, PdfBatesPipeline(), paths)


def _sources(tmp_path, *page_counts):
    sources = []

    for index, count in enumerate(page_counts):
        path = _save(tmp_path / f"belge{index}.pdf", [{}] * count)
        sources.append(BatesSource(path, f"belge{index}_no", count))

    return sources


def _files(tmp_path):
    return sorted(path.name for path in (tmp_path / "generated").glob("*"))


def test_batch_continues_and_records_each_document(tmp_path):
    sources = _sources(tmp_path, 3, 1, 2)
    (tmp_path / "generated").mkdir()
    existing = tmp_path / "generated/belge0_no.pdf"
    existing.write_bytes(b"eski")
    repository = _Repository()
    ratios = []

    result = _use_case(tmp_path, repository).execute(
        sources,
        BatesOptions(BatesFormat("A-", digits=2)),
        lambda stage, index, ratio: ratios.append((index, ratio)),
    )

    assert [
        (item.outcome.first_text, item.outcome.last_text)
        for item in result.numbered
    ] == [("A-01", "A-03"), ("A-04", "A-04"), ("A-05", "A-06")]
    assert not result.failed and not result.skipped
    assert ratios == sorted(ratios) and ratios[-1][1] <= 1
    # Aynı adlı dosya ezilmez.
    assert existing.read_bytes() == b"eski" and len(_files(tmp_path)) == 4

    for document in repository.documents:
        assert document.generation_type == "pdf_bates"
        assert document.sha256 == _sha(document.stored_path)


def test_failed_document_keeps_its_numbers_empty(tmp_path):
    sources = _sources(tmp_path, 2, 3, 2, 1)
    sources[1].path.write_bytes(b"%PDF-1.7\nbozuldu")
    repository = _Repository()

    result = _use_case(tmp_path, repository).execute(
        sources,
        BatesOptions(scope=PageScope.EVEN),
    )

    assert [item.path for item in result.failed] == [sources[1].path]
    assert result.skipped == (sources[3].path,)
    # Bozuk belgeye 2 numarası ayrılmıştı.
    assert [item.outcome.first_text for item in result.numbered] == [
        "000001",
        "000003",
    ]
    assert len(repository.documents) == 2


def test_cancel_and_record_failure_leave_nothing(tmp_path):
    sources = _sources(tmp_path, 2, 2)
    token = CancellationToken()
    repository = _Repository()

    def cancel_in_second(stage, index, ratio):
        if index == 1 and stage == BatesStage.VALIDATING:
            token.cancel()

    with pytest.raises(CompressionCancelled):
        _use_case(tmp_path, repository).execute(
            sources, BatesOptions(), cancel_in_second, token
        )

    assert not repository.documents and not _files(tmp_path)

    with pytest.raises(RuntimeError):
        _use_case(tmp_path, _Repository(fail_at=1)).execute(
            sources, BatesOptions()
        )

    assert not _files(tmp_path)


def test_cancel_during_the_final_syntax_check(tmp_path):
    source = _save(tmp_path / "a.pdf", [{}] * 40)
    token = CancellationToken()
    ratios = []

    def cancel_late(stage, ratio):
        ratios.append(ratio)

        if ratio > 0.8:
            token.cancel()

    with pytest.raises(CompressionCancelled):
        _number(
            source, tmp_path / "out.pdf", BatesOptions(), cancel_late, token
        )

    # Denetim sonuna kadar sürmeden durdu.
    assert len([ratio for ratio in ratios if ratio > 0.8]) == 1
    assert not (tmp_path / "out.pdf").exists()


def _number_table(columns, rows):
    """Numaraya benzeyen binlerce sayı içeren sayfa."""
    lines = [
        f"BT /F1 4 Tf {5 + column * 29} {3 + row * 5.9:.1f} Td "
        f"({(row * 7919 + column * 104729) % 99999}) Tj ET"
        for row in range(rows)
        for column in range(columns)
    ]

    return "\n".join(lines).encode()


def test_dense_numeric_page_is_checked_quickly(tmp_path):
    source = _save(
        tmp_path / "a.pdf", [{"content": _number_table(20, 140)}]
    )
    started = time.monotonic()

    _number(
        source, tmp_path / "out.pdf", BatesOptions(BatesFormat(digits=1))
    )

    # Bütün eşleşmeler denenseydi dakikalar sürerdi.
    assert time.monotonic() - started < 15


@pytest.mark.parametrize("unit", [0, -3, 10, 75])
def test_unusual_user_units(tmp_path, unit):
    scale = max(unit, 1)
    source = _save(
        tmp_path / "a.pdf",
        [{"box": (0, 0, 595 / scale, 842 / scale), "UserUnit": unit}],
    )
    plain = _save(tmp_path / "plain.pdf", [{}])

    for name in ("a", "plain"):
        _number(
            tmp_path / f"{name}.pdf",
            tmp_path / f"{name}_out.pdf",
            BatesOptions(BatesFormat(digits=1)),
        )

    # Numara, aynı büyüklükteki olağan sayfayla aynı yerdedir.
    assert _marked_area(
        _pixels(source, 1), _pixels(tmp_path / "a_out.pdf", 1)
    ) == pytest.approx(
        _marked_area(_pixels(plain, 1), _pixels(tmp_path / "plain_out.pdf", 1)),
        abs=0.005,
    )


def test_ligatures_and_compatibility_characters(tmp_path):
    source = _save(tmp_path / "a.pdf", [{}])

    for index, prefix in enumerate(("ﬁ-", "Oﬂu ", "m²-", "™ª")):
        _number(
            source,
            tmp_path / f"out{index}.pdf",
            BatesOptions(BatesFormat(prefix)),
        )


def test_selection_outside_all_documents(tmp_path):
    with pytest.raises(BatesError) as error:
        _use_case(tmp_path, _Repository()).execute(
            _sources(tmp_path, 1),
            BatesOptions(scope=PageScope.CUSTOM, pages=frozenset({9})),
        )

    assert error.value.reason == BatesErrorReason.NOTHING_TO_NUMBER
