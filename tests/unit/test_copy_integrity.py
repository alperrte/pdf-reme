"""Şifreli kopya kaynağın içeriğini eksiksiz taşımıyorsa yayınlanmaz."""

import re

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name
from pypdf import PasswordType, PdfReader

from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
    SourceRejectedError,
)
from pdf_reme.infrastructure.pdf.copy_integrity import (
    IncompleteCopyError,
    ensure_complete_copy,
)
from pdf_reme.infrastructure.pdf.pdf_security_service import (
    PdfSecurityService,
)

PASSWORD = "gizli-123"


def rich_pdf(path, change=None):
    """Metin, görsel, not, form ve yer imi olan üç sayfa; sonuncusu boştur."""
    with pikepdf.new() as pdf:
        for _ in range(3):
            pdf.add_blank_page()

        first, second = pdf.pages[0].obj, pdf.pages[1].obj
        image = pdf.make_stream(
            b"\x7f" * 12,
            Type=Name.XObject,
            Subtype=Name.Image,
            Width=2,
            Height=2,
            ColorSpace=Name.DeviceRGB,
            BitsPerComponent=8,
        )
        font = pdf.make_indirect(
            Dictionary(
                Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica
            )
        )
        first.Resources = Dictionary(
            Font=Dictionary(F1=font), XObject=Dictionary(Im1=image)
        )
        first.Contents = pdf.make_stream(
            b"BT /F1 12 Tf 20 20 Td (Bir) Tj ET /Im1 Do"
        )
        second.Contents = Array(
            [pdf.make_stream(b"0 0 9 9 re"), pdf.make_stream(b"f")]
        )
        field = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Widget,
                FT=Name.Tx,
                T="ad",
                V="değer",
                Rect=[0, 0, 50, 20],
                P=second,
            )
        )
        second.Annots = Array([field])
        pdf.Root.AcroForm = Dictionary(Fields=[field])

        with pdf.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("İkinci", 1))

        if change is not None:
            change(pdf)

        pdf.save(path)

    return path


def test_rich_document_survives_encryption(tmp_path):
    service = PdfSecurityService()
    source = rich_pdf(tmp_path / "source.pdf")
    before = source.read_bytes()
    encrypted, plain = tmp_path / "encrypted.pdf", tmp_path / "plain.pdf"

    assert service.encrypt(source, encrypted, PASSWORD).page_count == 3
    service.decrypt(encrypted, plain, PASSWORD)

    with pikepdf.open(source) as original, pikepdf.open(plain) as copy:
        ensure_complete_copy(original, copy)

    assert source.read_bytes() == before


def blank_contents(pdf):
    pdf.pages[2].obj.Contents = pdf.make_stream(b"")


def empty_contents_array(pdf):
    pdf.pages[2].obj.Contents = Array()


def no_resources(pdf):
    del pdf.pages[2].obj["/Resources"]


@pytest.mark.parametrize(
    "blank", [blank_contents, empty_contents_array, no_resources]
)
def test_blank_pages_are_valid(tmp_path, blank):
    source = rich_pdf(tmp_path / "source.pdf", blank)
    result = PdfSecurityService().encrypt(
        source, tmp_path / "encrypted.pdf", PASSWORD
    )

    assert result.page_count == 3


def shared_page_attributes(pdf):
    """Kaynaklar ve sayfa boyutu sayfalarda değil, sayfa ağacında yazar."""
    pdf.Root.Pages.Resources = pdf.pages[0].obj.Resources
    pdf.Root.Pages.MediaBox = pdf.pages[0].obj.MediaBox

    for page in list(pdf.Root.Pages.Kids):
        del page["/Resources"]
        del page["/MediaBox"]


def test_shared_page_attributes_are_kept(tmp_path):
    source = rich_pdf(tmp_path / "source.pdf", shared_page_attributes)
    copy = tmp_path / "encrypted.pdf"

    PdfSecurityService().encrypt(source, copy, PASSWORD)

    with pikepdf.open(copy, password=PASSWORD) as encrypted:
        assert "/Im1" in encrypted.pages[0].obj.Resources.XObject


def field_note(pdf):
    pdf.Root.AcroForm.Fields[0].TU = "ABCD"


# Belgede geçerli olan ama iki okuyucunun farklı yorumladığı yazımlar.
@pytest.mark.parametrize(
    ("text", "unusual"),
    [
        (b"/Im1", b"/Im\xfc"),
        (b"(ABCD)", b"(A\r\nD)"),
        (b"[ 0 0 50 20 ]", b"[0 0 50.0 20]"),
        (b"/Resources << >>", b"/Resources  null"),
    ],
    ids=[
        "name_not_utf8",
        "line_end_in_text",
        "decimal_number",
        "null_resources",
    ],
)
def test_unusual_but_valid_source_is_encrypted(tmp_path, text, unusual):
    source = rich_pdf(tmp_path / "source.pdf", field_note)
    data = source.read_bytes()
    assert text in data and len(text) == len(unusual)
    source.write_bytes(data.replace(text, unusual))

    result = PdfSecurityService().encrypt(
        source, tmp_path / "encrypted.pdf", PASSWORD
    )

    assert result.page_count == 3


@pytest.mark.parametrize("password", ["ş" * 100, "\ufb01le", "a\u00adb"])
def test_password_opens_the_copy(tmp_path, password):
    """Uzun ve sadeleştirilen parolalar her iki okuyucuda da geçerlidir."""
    source = rich_pdf(tmp_path / "source.pdf")
    encrypted, plain = tmp_path / "encrypted.pdf", tmp_path / "plain.pdf"
    service = PdfSecurityService()

    service.encrypt(source, encrypted, password)

    assert PdfReader(str(encrypted)).decrypt(password)
    assert service.decrypt(encrypted, plain, password).page_count == 3


@pytest.mark.parametrize(
    ("password", "owner_password"),
    [
        (PASSWORD, "sahip\u00a0\u00b2"),
        (PASSWORD, "sahip\U0001f511\u00b2"),
        ("a\u00adb", "sahip\U0001f511\u00b2"),
    ],
)
def test_both_passwords_open_the_copy(tmp_path, password, owner_password):
    """SASLprep iki paroladan yalnızca birini değiştirebilir."""
    source = rich_pdf(tmp_path / "source.pdf")
    encrypted = tmp_path / "encrypted.pdf"

    PdfSecurityService().encrypt(source, encrypted, password, owner_password)

    for entered, kind in (
        (password, PasswordType.USER_PASSWORD),
        (owner_password, PasswordType.OWNER_PASSWORD),
    ):
        assert PdfReader(str(encrypted)).decrypt(entered) == kind


@pytest.mark.parametrize("passwords", [("\u00ad",), (PASSWORD, "\u00ad")])
def test_invisible_password_is_rejected(tmp_path, passwords):
    """Sadeleşince boş kalan parola belgeyi herkese açardı."""
    source = rich_pdf(tmp_path / "source.pdf")

    with pytest.raises(ValueError, match="boş olamaz"):
        PdfSecurityService().encrypt(
            source, tmp_path / "encrypted.pdf", *passwords
        )


def test_document_with_plain_metadata_is_decrypted(tmp_path):
    """Üst veri, şifreli belgede açık bırakılmış olabilir."""
    source = tmp_path / "source.pdf"

    with pikepdf.open(rich_pdf(tmp_path / "plain.pdf")) as pdf:
        pdf.Root.Metadata = pdf.make_stream(
            b"<x:xmpmeta/>", Type=Name.Metadata, Subtype=Name.XML
        )
        pdf.save(
            source,
            encryption=pikepdf.Encryption(
                user=PASSWORD, owner=PASSWORD, metadata=False
            ),
        )

    result = PdfSecurityService().decrypt(
        source, tmp_path / "decrypted.pdf", PASSWORD
    )

    assert result.page_count == 3


def missing_object(data, start, number):
    """Başvuru dosyada olmayan 99 numaralı nesneye çevrilir."""
    digits = len(b"%d" % number)
    end = re.compile(rb" >>\n(endobj|stream)").search(data, start).start()

    # Nesnenin sonundaki boşluk atılır; nesne konumları kaymaz.
    return (
        data[:start]
        + b"99"
        + data[start + digits : end]
        + data[end + 2 - digits :]
    )


def freed_object(data, _start, number):
    """Nesne, dosyanın nesne tablosunda silinmiş gösterilir."""
    table = data.rindex(b"xref\n0 ") + len(b"xref\n")
    kind = data.index(b"\n", table) + 1 + number * 20 + 17
    assert data[kind : kind + 1] == b"n"

    return data[:kind] + b"f" + data[kind + 1 :]


def emptied_object(data, _start, number):
    """Nesnenin yeri durur ama içi sıfırlarla doludur."""
    start = data.index(b"\n%d 0 obj\n" % number) + len(b"\n%d 0 obj\n" % number)
    end = data.index(b"\nendobj", start)

    return data[:start] + bytes(end - start) + data[end:]


def unlisted_object(data, start, number):
    """Nesne dosyada durur ama nesne tablosunda yazmaz."""
    header = b"\n%d 0 obj\n"
    damaged = missing_object(freed_object(data, start, number), start, number)

    return damaged.replace(header % number, header % 99)


def lose_object(path, reference, lose):
    """`reference` girdisinin gösterdiği nesneyi dosyadan kaybettirir."""
    data = path.read_bytes()
    start = re.search(re.escape(reference) + rb"(?=\d)", data).end()
    damaged = lose(data, start, int(data[start:].split()[0]))
    assert len(damaged) == len(data)
    path.write_bytes(damaged)


def shared_resources(pdf):
    page = pdf.pages[0].obj
    page.Resources = pdf.make_indirect(page.Resources)


def nested_image(pdf):
    """Görsel sayfada değil, sayfanın çizdiği form nesnesinde durur."""
    page = pdf.pages[0].obj
    page.Resources.XObject.Fm1 = pdf.make_stream(
        b"/Im2 Do",
        Type=Name.XObject,
        Subtype=Name.Form,
        BBox=[0, 0, 9, 9],
        Resources=Dictionary(
            XObject=Dictionary(
                Im2=pdf.make_indirect(page.Resources.XObject.Im1)
            )
        ),
    )
    page.Contents = pdf.make_stream(b"/Fm1 Do")


@pytest.mark.parametrize(
    ("reference", "change"),
    [
        (b"/Contents ", None),
        (b"/Contents [ ", None),
        (b"/F1 ", None),
        (b"/Im1 ", None),
        (b"/Resources ", shared_resources),
        (b"/Im2 ", nested_image),
    ],
)
@pytest.mark.parametrize(
    "lose", [missing_object, freed_object, emptied_object]
)
def test_page_with_lost_content_is_rejected(tmp_path, reference, change, lose):
    source = rich_pdf(tmp_path / "source.pdf", change)
    lose_object(source, reference, lose)
    damaged = source.read_bytes()

    with pytest.raises(SourceRejectedError):
        PdfSecurityService().encrypt(
            source, tmp_path / "encrypted.pdf", PASSWORD
        )

    assert [path.name for path in tmp_path.iterdir()] == ["source.pdf"]
    assert source.read_bytes() == damaged


def stamp(pdf):
    """Notun görünümü sayfa içeriğinde değil, ayrı bir nesnededir."""
    look = pdf.make_stream(
        b"0 0 9 9 re f",
        Type=Name.XObject,
        Subtype=Name.Form,
        BBox=[0, 0, 9, 9],
    )
    note = Dictionary(
        Type=Name.Annot,
        Subtype=Name.Stamp,
        Rect=[0, 0, 9, 9],
        AP=Dictionary(N=look),
    )
    pdf.pages[2].obj.Annots = Array([pdf.make_indirect(note)])


def test_object_only_one_reader_finds_is_rejected(tmp_path):
    source = rich_pdf(tmp_path / "source.pdf", stamp)
    lose_object(source, b"/N ", unlisted_object)

    with pytest.raises(SourceRejectedError):
        PdfSecurityService().encrypt(
            source, tmp_path / "encrypted.pdf", PASSWORD
        )


def unused_font(pdf):
    pdf.pages[0].obj.Resources.Font.F2 = pdf.make_indirect(
        Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Courier)
    )


@pytest.mark.parametrize("lose", [missing_object, freed_object])
def test_unused_missing_resource_is_harmless(tmp_path, lose):
    source = rich_pdf(tmp_path / "source.pdf", unused_font)
    lose_object(source, b"/F2 ", lose)

    result = PdfSecurityService().encrypt(
        source, tmp_path / "encrypted.pdf", PASSWORD
    )

    assert result.page_count == 3


def drop_page(pdf):
    del pdf.pages[2]


def swap_pages(pdf):
    pdf.pages.reverse()


def empty_content(pdf):
    pdf.pages[0].obj.Contents = pdf.make_stream(b"")


def drop_content(pdf):
    del pdf.pages[1].obj["/Contents"]


def drop_image(pdf):
    del pdf.pages[0].obj.Resources.XObject["/Im1"]


def change_image(pdf):
    pdf.pages[0].obj.Resources.XObject.Im1.write(b"\x00" * 12)


def drop_font(pdf):
    del pdf.pages[0].obj.Resources["/Font"]


def drop_annotation(pdf):
    pdf.pages[1].obj.Annots = Array()


def change_form_value(pdf):
    pdf.Root.AcroForm.Fields[0].V = "başka"


def drop_form(pdf):
    del pdf.Root["/AcroForm"]


def drop_outline(pdf):
    del pdf.Root["/Outlines"]


def resize_page(pdf):
    pdf.pages[2].obj.MediaBox = [0, 0, 10, 10]


@pytest.mark.parametrize(
    "loss",
    [
        drop_page,
        swap_pages,
        empty_content,
        drop_content,
        drop_image,
        change_image,
        drop_font,
        drop_annotation,
        change_form_value,
        drop_form,
        drop_outline,
        resize_page,
    ],
)
def test_every_loss_in_the_copy_is_found(tmp_path, loss):
    source = rich_pdf(tmp_path / "source.pdf")
    copy = rich_pdf(tmp_path / "copy.pdf", loss)

    with (
        pikepdf.open(source) as original,
        pikepdf.open(copy) as damaged,
        pytest.raises(IncompleteCopyError),
    ):
        ensure_complete_copy(original, damaged)


@pytest.fixture
def after_writing(monkeypatch):
    """Şifreli kopya yazılır yazılmaz, denetlenmeden önce verilen işi yapar."""

    def install(action):
        save = pikepdf.Pdf.save

        def patched(pdf, target, **options):
            save(pdf, target, **options)

            with pikepdf.open(
                target, password=PASSWORD, allow_overwriting_input=True
            ) as copy:
                action(copy)
                save(copy, target, **options)

        monkeypatch.setattr(pikepdf.Pdf, "save", patched)

    return install


def test_copy_that_lost_content_is_not_published(tmp_path, after_writing):
    source = rich_pdf(tmp_path / "source.pdf")
    before = source.read_bytes()
    after_writing(drop_image)

    with pytest.raises(IncompleteCopyError):
        PdfSecurityService().encrypt(
            source, tmp_path / "encrypted.pdf", PASSWORD
        )

    assert [path.name for path in tmp_path.iterdir()] == ["source.pdf"]
    assert source.read_bytes() == before


def test_source_changed_during_encryption_is_reported(tmp_path, after_writing):
    source = rich_pdf(tmp_path / "source.pdf")
    before = source.read_bytes()

    def append_to_source(_copy):
        with source.open("ab") as handle:
            handle.write(b"\n% yeni")

    after_writing(append_to_source)

    with pytest.raises(CompressionError) as error:
        PdfSecurityService().encrypt(
            source, tmp_path / "encrypted.pdf", PASSWORD
        )

    assert error.value.reason == CompressionErrorReason.SOURCE_CHANGED
    assert [path.name for path in tmp_path.iterdir()] == ["source.pdf"]
    assert source.read_bytes() == before + b"\n% yeni"
