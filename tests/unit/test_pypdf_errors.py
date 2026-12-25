"""Daraltılan istisnaların hata yolları."""

import random
from io import BytesIO

import pytest
from PIL import Image
from pypdf import PdfWriter
from sqlalchemy.exc import OperationalError

from pdf_reme.application.use_cases.split_pdf import SplitPdfUseCase
from pdf_reme.infrastructure.filesystem.file_validation import validate_file
from pdf_reme.presentation.pages.library_page import _is_encrypted_pdf


def _pdf_bytes() -> bytes:
    writer = PdfWriter()

    for _ in range(3):
        writer.add_blank_page(200, 300)

    buffer = BytesIO()
    writer.write(buffer)

    return buffer.getvalue()


def _image_bytes(image_format: str) -> bytes:
    buffer = BytesIO()
    Image.effect_noise((40, 40), 40).save(buffer, image_format)

    return buffer.getvalue()


def _damaged(data: bytes, seed: int) -> bytes:
    rng = random.Random(seed)
    damaged = bytearray(data)

    for _ in range(rng.choice((1, 8, 60))):
        damaged[rng.randrange(len(damaged))] = rng.randrange(256)

    return bytes(damaged[: rng.randrange(1, len(damaged) + 1)])


@pytest.mark.parametrize(
    ("suffix", "data"),
    [
        (".pdf", _pdf_bytes()),
        (".png", _image_bytes("PNG")),
        (".jpg", _image_bytes("JPEG")),
    ],
)
def test_damaged_files_are_reported_instead_of_raising(
    tmp_path, suffix, data
):
    path = tmp_path / f"belge{suffix}"
    rejected = 0

    for seed in range(150):
        path.write_bytes(_damaged(data, seed))
        rejected += not validate_file(path).is_valid

        if suffix == ".pdf":
            assert _is_encrypted_pdf(str(path)) is False

    assert rejected


def test_malformed_encryption_is_rejected(tmp_path):
    path = tmp_path / "belge.pdf"
    path.write_bytes(
        b"%PDF-1.4\n1 0 obj\n<< /Pages 7 >>\nendobj\n"
        b"trailer << /Root 1 0 R /Encrypt 5 >>\nstartxref\n0\n%%EOF"
    )

    assert not validate_file(path).is_valid


class _FailingRepository:
    """İkinci kayıtta ve temizlikte hata verir."""

    def __init__(self) -> None:
        self.added = []
        self.deleted = []

    def add(self, document):
        if self.added:
            raise RuntimeError("kayıt eklenemedi")

        document.id = "ilk"
        self.added.append(document)

        return document

    def delete(self, document_id):
        self.deleted.append(document_id)
        raise OperationalError("DELETE", {}, Exception("kilitli"))


def test_split_cleanup_failure_does_not_hide_the_real_error(tmp_path):
    class Paths:
        generated_dir = tmp_path / "generated"

    class Splitter:
        def split_into_parts(self, output_dir, base_name, **_):
            paths = [output_dir / f"{base_name}_{n}.pdf" for n in (1, 2)]

            for path in paths:
                path.write_bytes(_pdf_bytes())

            return paths

    repository = _FailingRepository()

    with pytest.raises(RuntimeError, match="kayıt eklenemedi"):
        SplitPdfUseCase(
            repository, Splitter(), None, Paths()
        ).split_into_parts("kaynak.pdf", 2, "parça")

    assert repository.deleted == ["ilk"]
    assert list(Paths.generated_dir.iterdir()) == []
