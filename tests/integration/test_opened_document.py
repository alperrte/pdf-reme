"""Belgenin ortak açma mekanizması: ret nedenleri, politika ve sahiplik."""

import errno
from types import SimpleNamespace

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, String

from pdf_reme.application.compression.errors import (
    CompressionErrorReason,
    SourceRejectedError,
)
from pdf_reme.domain.document.page_geometry import PageGeometry
from pdf_reme.domain.document.refusal import (
    DocumentRefusalReason,
    DocumentRefusedError,
)
from pdf_reme.domain.document.source import StaleReferenceError
from pdf_reme.domain.document.values import DocumentValueError
from pdf_reme.infrastructure.pdf import (
    document_source,
    opened_document,
    pdf_decode_limits,
)
from pdf_reme.infrastructure.pdf.enhancement.page_geometry import PageFrame
from pdf_reme.infrastructure.pdf.opened_document import (
    DocumentClosedError,
    OpenedDocument,
)
from pdf_reme.infrastructure.pdf.page_geometry_reader import (
    read_page_geometry,
)
from pdf_reme.infrastructure.pdf.page_tree import has_complete_pages
from pdf_reme.infrastructure.pdf.pdf_source import open_compressible_source
from pdf_reme.infrastructure.pdf.pypdf_errors import PDF_READ_ERRORS

_STREAM = b"0 0 1 rg 10 10 20 20 re f " * 40


def _sign(pdf):
    pdf.Root.AcroForm = Dictionary(
        Fields=Array(
            [
                pdf.make_indirect(
                    Dictionary(
                        FT=Name.Sig,
                        T=String("Imza1"),
                        V=pdf.make_indirect(
                            Dictionary(
                                Type=Name.Sig,
                                Filter=Name("/Adobe.PPKLite"),
                                SubFilter=Name("/adbe.pkcs7.detached"),
                                ByteRange=Array([0, 10, 20, 10]),
                                Contents=String("imza"),
                            )
                        ),
                    )
                )
            ]
        ),
        SigFlags=3,
    )


def _write(path, *, change=None, **options):
    with pikepdf.new() as pdf:
        for number in range(3):
            page = pdf.add_blank_page(page_size=(200, 100))
            page.Contents = pdf.make_stream(_STREAM + b"%% %d" % number)

        if change is not None:
            change(pdf)

        pdf.save(path, **options)

    return path


def _encrypted(path, user="", change=None):
    return _write(
        path,
        change=change,
        encryption=pikepdf.Encryption(owner="sahip", user=user),
    )


def _broken_xref(path, change=None):
    _write(path, change=change)
    content = path.read_bytes()
    start = content.rindex(b"startxref")
    path.write_bytes(content[:start] + b"startxref\n7\n%%EOF\n")

    return path


def _lost_page(path):
    def damage(pdf):
        pdf.Root.Pages.Kids[1] = Dictionary()

    return _write(path, change=damage)


def _header_only(path):
    path.write_bytes(b"%PDF-1.7\n")

    return path


def _truncated_page_tree(path):
    """qpdf bu dosyada PdfError değil QpdfRuntimeError verir."""
    path.write_bytes(
        b"%PDF-1.7\n1 0 obj\n<< /Pages 2 0 R /Type /Catalog >>\n"
        b"2 0 obj\n<< /Name 3 /Kids [ 3 0 R 4 0 R 5 0 R ] /Type /Pages >>\n"
        b"3 0 obj\n<< /Contents 6 0 R /MediaBox [ 0 0 200 100 ] "
        b"/Parent 2 0 R /Resources << >> /Type /Page >>\n4 0 obj"
    )

    return path


def _damaged_unused_object(path):
    """Tek bir nesnenin konumu yanlıştır; qpdf bunu ancak o nesneyi
    okuyunca fark eder."""

    def add_unused(pdf):
        _sign(pdf)
        pdf.Root.Ek = pdf.make_indirect(Dictionary(Isaret=String("BURADA")))

    _write(
        path,
        change=add_unused,
        object_stream_mode=pikepdf.ObjectStreamMode.disable,
    )
    content = path.read_bytes()
    start = content.rindex(b" 0 obj", 0, content.index(b"BURADA"))
    start = content.rindex(b"\n", 0, start) + 1
    path.write_bytes(
        content.replace(b"%010d 00000 n" % start, b"%010d 00000 n" % 3)
    )

    return path


def _garbage(path):
    path.write_bytes(b"PDF degil" * 50)

    return path


def _assert_released(path):
    """Windows açık dosyanın adını değiştirtmez."""
    path.rename(path.with_name("tasindi.pdf"))


def _open(path, *, encrypted=False, signed=False):
    return OpenedDocument.open(
        path, allow_encrypted=encrypted, allow_signed=signed
    )


@pytest.fixture
def source(tmp_path):
    return tmp_path / "kaynak.pdf"


def test_valid_document_is_opened_and_released(source):
    _write(source)
    before = source.read_bytes()

    with _open(source) as document:
        reference = document.page_reference(2)

        assert document.page_count == 3
        assert document.page(reference).Contents.read_bytes().endswith(b"% 2")

    assert source.read_bytes() == before
    _assert_released(source)


@pytest.mark.parametrize(
    ("build", "reason"),
    [
        (_encrypted, DocumentRefusalReason.ENCRYPTED),
        (lambda path: _write(path, change=_sign), DocumentRefusalReason.SIGNED),
        # İki neden birden varsa V1'deki gibi önce şifre bildirilir.
        (
            lambda path: _encrypted(path, change=_sign),
            DocumentRefusalReason.ENCRYPTED,
        ),
        (_broken_xref, DocumentRefusalReason.CORRUPT),
        (_header_only, DocumentRefusalReason.CORRUPT),
        (_garbage, DocumentRefusalReason.CORRUPT),
        (_lost_page, DocumentRefusalReason.CORRUPT),
        (_truncated_page_tree, DocumentRefusalReason.CORRUPT),
    ],
    ids=[
        "encrypted",
        "signed",
        "encrypted and signed",
        "broken xref",
        "header only",
        "garbage",
        "lost page",
        "truncated page tree",
    ],
)
def test_refused_document_is_released_with_its_reason(source, build, reason):
    build(source)

    # Hata nesnesi yaşarken de dosya kapalı olmalıdır.
    with pytest.raises(DocumentRefusedError) as refusal:
        _open(source)

    assert refusal.value.reason is reason
    _assert_released(source)


def test_oversized_document_is_refused(source, monkeypatch):
    _write(source)
    monkeypatch.setattr(pdf_decode_limits, "MAX_CONTENT_BYTES", 100)

    with pytest.raises(DocumentRefusedError) as refusal:
        _open(source)

    assert refusal.value.reason is DocumentRefusalReason.TOO_LARGE
    _assert_released(source)


def test_caller_decides_whether_a_signature_is_an_obstacle(source):
    _write(source, change=_sign)

    with _open(source, signed=True) as document:
        assert document.page_count == 3


def test_caller_decides_whether_encryption_is_an_obstacle(source):
    _encrypted(source)

    with _open(source, encrypted=True) as document:
        assert document.page_count == 3


def test_permission_does_not_open_a_document_that_needs_a_password(source):
    _encrypted(source, user="parola")

    with pytest.raises(DocumentRefusedError) as refusal:
        _open(source, encrypted=True)

    assert refusal.value.reason is DocumentRefusalReason.ENCRYPTED


def test_permissions_do_not_relax_the_damage_checks(source):
    _broken_xref(source, change=_sign)

    with pytest.raises(DocumentRefusedError) as refusal:
        _open(source, encrypted=True, signed=True)

    assert refusal.value.reason is DocumentRefusalReason.CORRUPT


def test_permission_does_not_hide_damage_found_late(source):
    """İmza ilk nesnelerde bulunsa da bütün nesneler okunmuş olmalıdır."""
    _damaged_unused_object(source)

    with pytest.raises(DocumentRefusedError) as refusal:
        _open(source, signed=True)

    assert refusal.value.reason is DocumentRefusalReason.CORRUPT


def test_allowing_signatures_does_not_allow_encryption(source):
    _encrypted(source)

    with pytest.raises(DocumentRefusedError) as refusal:
        _open(source, signed=True)

    assert refusal.value.reason is DocumentRefusalReason.ENCRYPTED


@pytest.mark.parametrize(
    "error",
    [UnicodeDecodeError("utf-8", b"\xff", 0, 1, "x"), pikepdf.PdfError("x")],
    ids=["name", "object"],
)
def test_damage_found_during_the_checks_is_reported(
    source, monkeypatch, error
):
    _write(source)

    def fail(pdf):
        raise error

    monkeypatch.setattr(document_source, "contains_signature", fail)

    with pytest.raises(DocumentRefusedError) as refusal:
        _open(source)

    assert refusal.value.reason is DocumentRefusalReason.CORRUPT
    assert refusal.value.__cause__ is error
    _assert_released(source)


@pytest.mark.parametrize(
    "error",
    [OSError(errno.EIO, "disk"), PermissionError(errno.EACCES, "izin")],
    ids=["disk", "permission"],
)
def test_failure_to_open_the_file_is_not_damage(source, monkeypatch, error):
    _write(source)

    def fail(path):
        raise error

    monkeypatch.setattr(document_source.pikepdf, "open", fail)

    with pytest.raises(OSError) as failure:
        _open(source)

    assert failure.value is error


@pytest.mark.parametrize(
    "error", [OSError(errno.EIO, "disk"), MemoryError()], ids=["disk", "memory"]
)
def test_failure_while_counting_pages_is_not_damage(
    source, monkeypatch, error
):
    _write(source)

    def fail(stream):
        raise error

    monkeypatch.setattr(opened_document, "PdfReader", fail)

    with pytest.raises(type(error)) as failure:
        _open(source)

    assert failure.value is error
    _assert_released(source)


@pytest.mark.parametrize(
    "error", [KeyError("/Pages"), OSError("çözücü")], ids=["key", "decoder"]
)
def test_page_tree_the_second_reader_cannot_read_is_damage(
    source, monkeypatch, error
):
    _write(source)

    def fail(stream):
        raise error

    monkeypatch.setattr(opened_document, "PdfReader", fail)

    with pytest.raises(DocumentRefusedError) as refusal:
        _open(source)

    assert refusal.value.reason is DocumentRefusalReason.CORRUPT
    _assert_released(source)


@pytest.mark.parametrize(
    ("tree", "first", "second", "complete"),
    [
        ({"/Count": 3}, 3, 3, True),
        ({"/Count": 4}, 3, 3, False),
        ({"/Count": 3}, 3, 4, False),
        ({"/Count": 3}, 2, 3, False),
        ({"/Count": 0}, 0, 0, False),
        ({}, 3, 3, False),
    ],
)
def test_both_readers_and_the_document_must_agree(
    tree, first, second, complete
):
    reader = SimpleNamespace(
        pages=[None] * first, root_object={"/Pages": tree}
    )
    pdf = SimpleNamespace(pages=[None] * second)

    assert has_complete_pages(reader, pdf) is complete


def test_unexpected_error_also_releases_the_file(source, monkeypatch):
    _write(source)

    def interrupt(pdf):
        raise KeyboardInterrupt

    monkeypatch.setattr(document_source, "exceeds_decode_limits", interrupt)

    with pytest.raises(KeyboardInterrupt):
        _open(source)

    _assert_released(source)


def test_file_problems_are_not_reported_as_damage(source, tmp_path):
    with pytest.raises(FileNotFoundError):
        _open(source)

    folder = tmp_path / "klasor.pdf"
    folder.mkdir()

    with pytest.raises(ValueError, match="dosya olmalıdır"):
        _open(folder)

    with pytest.raises(ValueError, match="PDF olmalıdır"):
        _open(_write(tmp_path / "belge.txt"))


def test_source_changed_while_opening_is_refused(source, monkeypatch):
    _write(source)
    original = opened_document.open_document

    def change_after_opening(path, **policy):
        pdf = original(path, **policy)

        with path.open("ab") as stream:
            stream.write(b"\n")

        return pdf

    monkeypatch.setattr(opened_document, "open_document", change_after_opening)

    with pytest.raises(DocumentRefusedError) as refusal:
        _open(source)

    assert refusal.value.reason is DocumentRefusalReason.CHANGED
    _assert_released(source)


def test_source_changed_later_is_noticed(source):
    _write(source)

    with _open(source) as document:
        document.ensure_source_unchanged()

        with source.open("ab") as stream:
            stream.write(b"\n")

        with pytest.raises(DocumentRefusedError) as refusal:
            document.ensure_source_unchanged()

    assert refusal.value.reason is DocumentRefusalReason.CHANGED


def test_reopening_the_same_file_invalidates_references(source):
    _write(source)

    with _open(source) as first:
        reference = first.page_reference(0)

    with _open(source) as second, pytest.raises(StaleReferenceError):
        second.page(reference)


def test_page_outside_the_document_is_refused(source):
    _write(source)

    with _open(source) as document:
        with pytest.raises(IndexError):
            document.page_reference(3)

        with pytest.raises(DocumentValueError):
            document.page_reference(-1)


def test_closed_document_gives_no_pages(source):
    _write(source)
    document = _open(source)
    reference = document.page_reference(0)
    document.close()
    document.close()

    with pytest.raises(DocumentClosedError):
        document.page(reference)

    with pytest.raises(DocumentClosedError):
        _ = document.page_count

    # "Dosya hasarlı" sanılıp yutulmaz.
    assert not issubclass(DocumentClosedError, PDF_READ_ERRORS)


@pytest.mark.parametrize(
    ("build", "reason", "message"),
    [
        (
            _encrypted,
            CompressionErrorReason.SOURCE_ENCRYPTED,
            "Şifreli PDF sıkıştırılamaz.",
        ),
        (
            lambda path: _write(path, change=_sign),
            CompressionErrorReason.SOURCE_SIGNED,
            (
                "Dijital imzalı PDF sıkıştırılamaz; "
                "değişiklik imzayı geçersiz kılar."
            ),
        ),
        (
            _garbage,
            CompressionErrorReason.SOURCE_CORRUPT,
            "PDF dosyası hasarlı veya açılamıyor.",
        ),
        (
            _truncated_page_tree,
            CompressionErrorReason.SOURCE_CORRUPT,
            "PDF dosyası hasarlı veya açılamıyor.",
        ),
    ],
    ids=["encrypted", "signed", "corrupt", "truncated page tree"],
)
def test_v1_tools_keep_their_reasons_and_messages(
    source, build, reason, message
):
    build(source)

    with pytest.raises(SourceRejectedError) as rejection:
        open_compressible_source(source)

    assert rejection.value.reason is reason
    assert str(rejection.value) == message
    # Ortak mekanizmanın hatası V1 kullanıcısına sızmaz.
    assert not isinstance(rejection.value.__cause__, DocumentRefusedError)


def _page(pdf, **entries):
    page = pdf.add_blank_page(page_size=(600, 800))

    for key, value in entries.items():
        page.obj[f"/{key}"] = value

    return page


@pytest.mark.parametrize(
    "entries",
    [
        {},
        {"Rotate": 90},
        {"Rotate": -90},
        {"Rotate": 450},
        {"Rotate": 45},
        {"Rotate": 135},
        {"CropBox": Array([100, 50, 300, 450]), "Rotate": 270},
        {"CropBox": Array([300, 450, 100, 50]), "Rotate": 180},
        {"CropBox": Array([-50, -50, 2000, 700])},
        {"MediaBox": Array([-100, -20, 500, 300]), "UserUnit": 2},
        {"MediaBox": Array([False, False, 600, 800])},
        {"UserUnit": 0},
        {"UserUnit": Name.Yok},
    ],
    ids=str,
)
def test_page_geometry_matches_v1(entries):
    with pikepdf.new() as pdf:
        page = _page(pdf, **entries)
        frame, geometry = PageFrame.of(page), read_page_geometry(page)

    matrix = geometry.to_display
    visible = geometry.visible_box

    assert (visible.left, visible.bottom, visible.right, visible.top) == (
        frame.visible.left,
        frame.visible.bottom,
        frame.visible.right,
        frame.visible.top,
    )
    assert geometry.display_size == (frame.width, frame.height)
    assert geometry.user_unit == frame.user_unit
    assert [
        [matrix.a, matrix.b, 0],
        [matrix.c, matrix.d, 0],
        [matrix.e, matrix.f, 1],
    ] == frame.to_display.tolist()


def test_page_boxes_are_inherited_from_the_page_tree(source):
    def inherit(pdf):
        pdf.Root.Pages.MediaBox = Array([0, 0, 300, 400])
        pdf.Root.Pages.Rotate = 90

        for page in pdf.pages:
            del page.obj.MediaBox

    _write(source, change=inherit)

    with _open(source) as document:
        geometry = read_page_geometry(
            document.page(document.page_reference(1))
        )

    # Model belge kapandıktan sonra da okunur.
    assert isinstance(geometry, PageGeometry)
    assert geometry.display_size == (400, 300)


@pytest.mark.parametrize(
    "box",
    [
        Array([0, 0, 10]),
        Array([0, 0, 10, 10, 10]),
        Array([0, 0, Name.X, 10]),
        Array([0, 0, 0, 0]),
        5,
    ],
    ids=str,
)
def test_unreadable_page_box_is_refused(box):
    with pikepdf.new() as pdf:
        page = _page(pdf, MediaBox=box)

        with pytest.raises(DocumentValueError):
            read_page_geometry(page)


def test_page_box_that_is_a_stream_is_refused():
    """pikepdf böyle bir kutu için kendi hatasını verir."""
    with pikepdf.new() as pdf:
        page = _page(pdf, MediaBox=Array([0, 0, 10, 10]))
        page.obj.CropBox = pdf.make_stream(b"")

        with pytest.raises(DocumentValueError):
            read_page_geometry(page)
