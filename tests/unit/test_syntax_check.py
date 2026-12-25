"""Son sözdizimi denetimi: yeni bozulma yakalanır, değişmeyen veri
yeniden çözülmez."""

from io import BytesIO

import pikepdf
import pytest
from pikepdf import Dictionary, Name
from PIL import Image

from pdf_reme.application.compression.cancellation import (
    CancellationToken,
    CompressionCancelled,
)
from pdf_reme.infrastructure.pdf import syntax_check
from pdf_reme.infrastructure.pdf.syntax_check import has_new_syntax_problems


def _jpeg():
    buffer = BytesIO()
    Image.effect_noise((160, 160), 60).convert("RGB").save(buffer, "JPEG")

    return buffer.getvalue()


def _save(path, data, coding, content=b"q Q"):
    with pikepdf.new() as pdf:
        page = pdf.add_blank_page()
        image = pdf.make_stream(b"")
        image.write(data, filter=coding)
        image.Type = Name.XObject
        image.Subtype = Name.Image
        image.Width = image.Height = 160
        image.BitsPerComponent = 8
        image.ColorSpace = Name.DeviceRGB
        page.Resources = Dictionary(
            XObject=Dictionary(Im0=pdf.make_indirect(image))
        )
        page.Contents = pdf.make_stream(content)
        pdf.save(path, compress_streams=False)

    return path


def _has_new(source, candidate, **options):
    return has_new_syntax_problems(
        source, candidate, CancellationToken(), **options
    )


@pytest.fixture
def source(tmp_path):
    return _save(tmp_path / "s.pdf", _jpeg(), Name.DCTDecode)


@pytest.mark.parametrize(
    ("data", "coding"),
    [
        (_jpeg()[:-3000], Name.DCTDecode),
        (b"jpeg degil", Name.DCTDecode),
        (b"zlib degil", Name.FlateDecode),
    ],
    ids=["truncated_jpeg", "not_jpeg", "not_flate"],
)
def test_newly_damaged_image_is_reported(source, tmp_path, data, coding):
    assert _has_new(source, _save(tmp_path / "c.pdf", data, coding))


def test_new_content_problem_is_reported(source, tmp_path):
    candidate = _save(
        tmp_path / "c.pdf", _jpeg(), Name.DCTDecode, content=b"q ] >> Q"
    )

    assert _has_new(source, candidate)


@pytest.mark.parametrize(
    "coding",
    [Name.DCTDecode, pikepdf.Array([Name.DCTDecode])],
    ids=["name", "array"],
)
def test_valid_new_image_needs_no_full_check(
    source, tmp_path, monkeypatch, coding
):
    monkeypatch.setattr(
        syntax_check,
        "_full_check_finds_new",
        lambda *args: pytest.fail("tam denetim çalıştı"),
    )

    assert not _has_new(source, _save(tmp_path / "c.pdf", _jpeg(), coding))


def test_undecodable_coding_is_left_to_the_viewer(
    source, tmp_path, monkeypatch
):
    monkeypatch.setattr(
        syntax_check,
        "_full_check_finds_new",
        lambda *args: pytest.fail("tam denetim çalıştı"),
    )
    candidate = _save(tmp_path / "c.pdf", b"g4", Name.CCITTFaxDecode)

    assert not _has_new(source, candidate)


def test_cancel_stops_the_check(source):
    token = CancellationToken()
    token.cancel()

    with pytest.raises(CompressionCancelled):
        has_new_syntax_problems(source, source, token)
