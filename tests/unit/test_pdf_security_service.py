from pathlib import Path

import pikepdf
import pytest
from pypdf import (
    PasswordType,
    PdfReader,
    PdfWriter,
)

from pdf_reme.application.compression.errors import (
    CompressionErrorReason,
    SourceRejectedError,
)
from pdf_reme.infrastructure.pdf.pdf_security_service import (
    PdfSecurityService,
)


def create_pdf(
    path: Path,
    pages: int = 3,
) -> Path:
    writer = PdfWriter()

    for _ in range(pages):
        writer.add_blank_page(
            width=500,
            height=700,
        )

    with path.open("wb") as file:
        writer.write(file)

    return path


def test_encrypt_creates_encrypted_pdf(
    tmp_path,
):
    service = PdfSecurityService()

    source = create_pdf(
        tmp_path / "source.pdf"
    )

    output = (
        tmp_path / "encrypted.pdf"
    )

    result = service.encrypt(
        source,
        output,
        "secret123",
    )

    reader = PdfReader(
        str(output)
    )

    assert result.encrypted is True
    assert reader.is_encrypted

    assert (
        reader.decrypt("secret123")
        != PasswordType.NOT_DECRYPTED
    )

    assert len(reader.pages) == 3


def test_decrypt_creates_plain_pdf(
    tmp_path,
):
    service = PdfSecurityService()

    source = create_pdf(
        tmp_path / "source.pdf"
    )

    encrypted = (
        tmp_path / "encrypted.pdf"
    )

    unlocked = (
        tmp_path / "unlocked.pdf"
    )

    service.encrypt(
        source,
        encrypted,
        "secret123",
    )

    result = service.decrypt(
        encrypted,
        unlocked,
        "secret123",
    )

    reader = PdfReader(
        str(unlocked)
    )

    assert result.encrypted is False
    assert reader.is_encrypted is False
    assert len(reader.pages) == 3


def test_wrong_password_is_rejected(
    tmp_path,
):
    service = PdfSecurityService()

    source = create_pdf(
        tmp_path / "source.pdf"
    )

    encrypted = (
        tmp_path / "encrypted.pdf"
    )

    service.encrypt(
        source,
        encrypted,
        "correct-password",
    )

    with pytest.raises(
        ValueError,
        match="yanlış",
    ):
        service.decrypt(
            encrypted,
            tmp_path / "unlocked.pdf",
            "wrong-password",
        )


def test_encrypt_rejects_already_encrypted_pdf(
    tmp_path,
):
    service = PdfSecurityService()

    source = create_pdf(
        tmp_path / "source.pdf"
    )

    encrypted = (
        tmp_path / "encrypted.pdf"
    )

    service.encrypt(
        source,
        encrypted,
        "secret",
    )

    with pytest.raises(
        ValueError,
        match="zaten şifreli",
    ):
        service.encrypt(
            encrypted,
            tmp_path / "second.pdf",
            "new-secret",
        )


def test_decrypt_rejects_plain_pdf(
    tmp_path,
):
    service = PdfSecurityService()

    source = create_pdf(
        tmp_path / "source.pdf"
    )

    with pytest.raises(
        ValueError,
        match="şifreli değil",
    ):
        service.decrypt(
            source,
            tmp_path / "output.pdf",
            "secret",
        )


def test_missing_source_is_rejected(
    tmp_path,
):
    service = PdfSecurityService()

    with pytest.raises(
        FileNotFoundError,
    ):
        service.encrypt(
            tmp_path / "missing.pdf",
            tmp_path / "output.pdf",
            "secret",
        )


def test_non_pdf_is_rejected(
    tmp_path,
):
    service = PdfSecurityService()

    source = tmp_path / "file.txt"
    source.write_text("test")

    with pytest.raises(
        ValueError,
        match="Yalnızca PDF",
    ):
        service.encrypt(
            source,
            tmp_path / "output.pdf",
            "secret",
        )


def test_source_cannot_be_overwritten(
    tmp_path,
):
    service = PdfSecurityService()

    source = create_pdf(
        tmp_path / "source.pdf"
    )

    with pytest.raises(
        ValueError,
        match="üzerine",
    ):
        service.encrypt(
            source,
            source,
            "secret",
        )


def test_blank_password_is_rejected(
    tmp_path,
):
    service = PdfSecurityService()

    source = create_pdf(
        tmp_path / "source.pdf"
    )

    with pytest.raises(
        ValueError,
        match="boş",
    ):
        service.encrypt(
            source,
            tmp_path / "output.pdf",
            "   ",
        )


def test_output_must_be_pdf(
    tmp_path,
):
    service = PdfSecurityService()

    source = create_pdf(
        tmp_path / "source.pdf"
    )

    with pytest.raises(
        ValueError,
        match="Çıktı dosyası PDF",
    ):
        service.encrypt(
            source,
            tmp_path / "output.txt",
            "secret",
        )


def test_encryption_uses_the_current_aes_256_revision(tmp_path):
    """Revizyon 5 kaldırıldı: parolası çok daha hızlı denenebiliyor."""
    output = tmp_path / "encrypted.pdf"
    PdfSecurityService().encrypt(
        create_pdf(tmp_path / "source.pdf"), output, "şifre-ğüİ"
    )

    with pikepdf.open(output, password="şifre-ğüİ") as pdf:
        assert (pdf.encryption.R, pdf.encryption.bits) == (6, 256)


def save_page_tree(path, damage=None, encryption=False):
    """Üçer sayfalı iki dalı olan PDF; `damage` ağacı değiştirir."""
    with pikepdf.new() as pdf:
        for _ in range(6):
            pdf.add_blank_page()

        pages = [page.obj for page in pdf.pages]
        root = pdf.Root.Pages
        branches = []

        for start in (0, 3):
            branch = pdf.make_indirect(
                pikepdf.Dictionary(
                    Type=pikepdf.Name.Pages,
                    Parent=root,
                    Kids=pikepdf.Array(pages[start : start + 3]),
                    Count=3,
                )
            )

            for page in branch.Kids:
                page.Parent = branch

            branches.append(branch)

        root.Kids = pikepdf.Array(branches)

        if damage is not None:
            damage(pdf, root)

        pdf.save(
            path,
            encryption=pikepdf.Encryption(user="secret", owner="secret")
            if encryption
            else False,
        )

    return path


def unreadable_branch(_pdf, root):
    root.Kids[0].Type = pikepdf.Name("/Oages")


def no_pages(_pdf, root):
    root.Kids = pikepdf.Array()
    root.Count = 0


@pytest.mark.parametrize("damage", [unreadable_branch, no_pages])
@pytest.mark.parametrize("operation", ["encrypt", "decrypt"])
def test_pages_are_not_silently_lost(tmp_path, operation, damage):
    source = save_page_tree(
        tmp_path / "source.pdf", damage, encryption=operation == "decrypt"
    )
    output = tmp_path / "output.pdf"

    with pytest.raises(SourceRejectedError) as error:
        getattr(PdfSecurityService(), operation)(source, output, "secret")

    assert error.value.reason == CompressionErrorReason.SOURCE_CORRUPT
    assert not output.exists()


def test_missing_page_count_is_rejected(tmp_path):
    source = save_page_tree(tmp_path / "source.pdf")
    # pikepdf eksik sayıyı kaydederken tamamlar.
    source.write_bytes(source.read_bytes().replace(b"/Count 6", b"/Coun_ 6"))
    output = tmp_path / "output.pdf"

    with pytest.raises(SourceRejectedError):
        PdfSecurityService().encrypt(source, output, "secret")

    assert not output.exists()


def indirect_count(pdf, root):
    root.Count = pdf.make_indirect(6)


@pytest.mark.parametrize("damage", [None, indirect_count])
def test_nested_page_tree_keeps_every_page(tmp_path, damage):
    service = PdfSecurityService()
    source = save_page_tree(tmp_path / "source.pdf", damage)
    encrypted, plain = tmp_path / "encrypted.pdf", tmp_path / "plain.pdf"

    assert service.encrypt(source, encrypted, "secret").page_count == 6
    assert service.decrypt(encrypted, plain, "secret").page_count == 6

    with pikepdf.open(plain) as pdf:
        assert len(pdf.pages) == 6
