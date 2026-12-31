"""Sayfa ağacı hasarlı PDF, eksik sayfayla sessizce işlenmez."""

from types import SimpleNamespace

import pikepdf
import pytest
from pikepdf import Dictionary, Name

from pdf_reme.application.compression.errors import (
    CompressionErrorReason,
    SourceRejectedError,
)
from pdf_reme.application.services.page_selection_parser import (
    PageSelectionParser,
)
from pdf_reme.application.use_cases.split_pdf import SplitPdfUseCase
from pdf_reme.domain.document.refusal import (
    DocumentRefusalReason,
    DocumentRefusedError,
)
from pdf_reme.infrastructure.conversion.pdf_to_image_service import (
    PdfToImageService,
)
from pdf_reme.infrastructure.pdf.editing.pdf_document_editor import (
    open_session,
)
from pdf_reme.infrastructure.pdf.pdf_merge_service import PdfMergeService
from pdf_reme.infrastructure.pdf.pdf_split_service import PdfSplitService


def three_pages(path, damage=None, declared=3):
    with pikepdf.new() as pdf:
        for _ in range(3):
            pdf.add_blank_page(page_size=(72, 72))

        if damage is not None:
            damage(pdf.Root.Pages)

        pdf.save(path)

    # pikepdf bildirilen sayıyı kaydederken düzeltir.
    path.write_bytes(
        path.read_bytes().replace(b"/Count 3", b"/Count %d" % declared)
    )

    return path


def lost_page(tree):
    tree.Kids[1] = Dictionary()


def unreadable_page(tree):
    tree.Kids[1].Type = Name("/Oage")


def lost_branch(tree):
    tree.Kids[1] = Dictionary(Type=Name.Pages, Count=1)


def extract(source, folder):
    PdfSplitService().extract_pages(source, [1], folder / "out.pdf")


def split(source, folder):
    PdfSplitService().split_into_parts(source, 2, folder)


def merge(source, folder):
    healthy = three_pages(folder.parent / "healthy.pdf")
    PdfMergeService().merge([healthy, source], folder / "out.pdf")


def delete_page(source, folder):
    with open_session(source) as session:
        session.delete_pages(session.order[:1])
        session.save_as(folder / "out.pdf")


def convert_to_images(source, folder):
    PdfToImageService().convert_to_jpg(source, folder, "sayfa", dpi=72)


def select_pages(source, folder):
    SplitPdfUseCase(
        None,
        PdfSplitService(),
        PageSelectionParser(),
        SimpleNamespace(generated_dir=folder),
    ).extract_selected_pages(source, "1-2", "seçim")


OPERATIONS = [
    extract,
    split,
    merge,
    convert_to_images,
    select_pages,
]


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "outputs"
    path.mkdir()

    return path


DAMAGES = pytest.mark.parametrize(
    ("damage", "declared"),
    [(lost_page, 3), (unreadable_page, 3), (lost_branch, 3), (None, 5)],
)


@DAMAGES
def test_missing_pages_stop_the_editor(tmp_path, folder, damage, declared):
    source = three_pages(tmp_path / "source.pdf", damage, declared)
    before = source.read_bytes()

    with pytest.raises(DocumentRefusedError) as error:
        delete_page(source, folder)

    assert error.value.reason == DocumentRefusalReason.CORRUPT
    assert not list(folder.iterdir())
    assert source.read_bytes() == before


@pytest.mark.parametrize("operation", OPERATIONS)
@DAMAGES
def test_missing_pages_stop_the_operation(
    tmp_path, folder, operation, damage, declared
):
    source = three_pages(tmp_path / "source.pdf", damage, declared)
    before = source.read_bytes()

    with pytest.raises(SourceRejectedError) as error:
        operation(source, folder)

    assert error.value.reason == CompressionErrorReason.SOURCE_CORRUPT
    assert not [path for path in folder.rglob("*") if path.is_file()]
    assert source.read_bytes() == before


@pytest.mark.parametrize("operation", [*OPERATIONS[:-1], delete_page])
def test_healthy_document_is_processed(tmp_path, folder, operation):
    operation(three_pages(tmp_path / "source.pdf"), folder)

    assert list(folder.iterdir())
