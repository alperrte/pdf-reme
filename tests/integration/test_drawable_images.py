"""Çizim kütüphanesini kapatan JPEG 2000 görsellerin yüklenmeden ayrılması.

Çöken belge burada üretilmez ve çizilmez: denetim, birbirinden ayrı geçerli
parçalarla; onu çağıran yerler ise denetimin yanıtı değiştirilerek sınanır."""

import base64
import zlib
from types import SimpleNamespace

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name
from PIL import Image

from pdf_reme.application.compression.errors import CompressionError
from pdf_reme.application.editing.pages import PageEditError
from pdf_reme.application.enhancement.result import SkipReason
from pdf_reme.domain.document.refusal import (
    DocumentRefusalReason,
    DocumentRefusedError,
)
from pdf_reme.infrastructure.conversion import pdf_to_image_service
from pdf_reme.infrastructure.pdf import (
    drawable_images,
    jpx_header,
    pdf_page_renderer,
)
from pdf_reme.infrastructure.pdf.editing import pdf_document_editor
from pdf_reme.infrastructure.pdf.enhancement import page_canvas
from tests.integration.editing_samples import (
    open_session,
    text_page,
    write_document,
)
from tests.integration.image_samples import (
    file_bytes,
    image_object,
    picture_page,
    quarters,
)

PLACE = (200, 0, 0, 150, 100, 400)


def jpx(mode="RGB"):
    return file_bytes(quarters().convert(mode), "JPEG2000")


@pytest.fixture
def pdf():
    with pikepdf.new() as document:
        yield document


def profile(pdf, components):
    return Array([Name.ICCBased, pdf.make_stream(b"profil", N=components)])


@pytest.mark.parametrize(
    ("mode", "count"), [("L", 1), ("LA", 2), ("RGB", 3), ("RGBA", 4)]
)
@pytest.mark.parametrize("has_header", [True, False])
def test_the_components_of_a_picture(mode, count, has_header):
    """Başlığı olmayan, yalnız kod akışı taşıyan veri de okunur."""
    image = quarters().convert(mode)
    data = file_bytes(image, "JPEG2000", no_jp2=not has_header)

    assert data.startswith(b"\xff\x4f") is not has_header
    assert jpx_header.component_count(data) == count
    assert jpx_header.sample_bits(data) == 8


def test_the_depth_of_a_sixteen_bit_picture():
    data = file_bytes(Image.new("I;16", (20, 20), 0x8123), "JPEG2000")

    assert jpx_header.sample_bits(data) == 16
    assert jpx_header.component_count(data) == 1


@pytest.mark.parametrize("data", [b"", b"metin", b"\xff\x4f\xff\x51kisa"])
def test_data_without_a_header_has_no_components(data):
    assert jpx_header.component_count(data) == 0
    assert jpx_header.sample_bits(data) == 0


def is_drawable(space, data, named=None):
    """Görselin yerinde, belgeye yazılmayan bir vekil durur."""
    image = SimpleNamespace(
        ColorSpace=space,
        read_raw_bytes=lambda: data,
        get=lambda _key: Name.JPXDecode,
    )

    return drawable_images._is_image_drawable(image, named or {})


def test_a_color_space_wanting_more_than_the_picture_has(pdf):
    lab = Array([Name.Lab, Dictionary(WhitePoint=Array([1, 1, 1]))])
    inks = Array([Name.Cyan, Name.Magenta])
    device_n = Array([Name.DeviceN, inks, Name.DeviceCMYK, Dictionary()])

    for space in (profile(pdf, 3), lab, device_n):
        assert not is_drawable(space, jpx("L"))
        assert is_drawable(space, jpx("RGB"))

    assert not is_drawable(profile(pdf, 4), jpx("RGB"))
    assert is_drawable(profile(pdf, 1), jpx("L"))
    # Okunamayan verinin bileşeni yoktur.
    assert not is_drawable(profile(pdf, 3), b"bozuk")


def test_a_named_color_space_is_looked_up(pdf):
    """Cihaz adları ancak sayfa onları başka bir alana yönlendirince
    sakıncalıdır."""
    for name in (Name.DeviceRGB, Name.DeviceCMYK, Name.Bilinmeyen):
        assert is_drawable(name, jpx("L"))

    wide = profile(pdf, 3)

    for space, key in (
        (Name.DeviceRGB, "/DefaultRGB"),
        (Name.Ozel, "/Ozel"),
        (Array([Name.Ozel]), "/Ozel"),
    ):
        assert not is_drawable(space, jpx("L"), {key: [wide]})
        assert is_drawable(space, jpx("RGB"), {key: [wide]})


def test_named_spaces_are_collected_from_pages_and_forms(pdf):
    first, second = profile(pdf, 1), profile(pdf, 3)
    page = pdf.add_blank_page().obj
    page.Resources = Dictionary(ColorSpace=Dictionary(Ozel=first))
    pdf.Root.Bicim = pdf.make_stream(
        b"", Resources=Dictionary(ColorSpace=Dictionary(Ozel=second))
    )
    found = drawable_images._named_spaces(pdf)["/Ozel"]

    assert sorted(int(space[1].N) for space in found) == [1, 3]


@pytest.mark.parametrize("space", ["device", "profile", "none", "gray"])
def test_sound_pictures_are_drawn(tmp_path, space):
    def build(pdf):
        image = quarters().convert("L" if space == "gray" else "RGB")
        item = image_object(pdf, image)
        item.write(file_bytes(image, "JPEG2000"), filter=Name.JPXDecode)

        if space == "profile":
            item.ColorSpace = profile(pdf, 3)
        elif space == "none":
            del item.ColorSpace

        picture_page(("Im0", item, PLACE))(pdf)

    path = write_document(tmp_path / "belge.pdf", build)

    assert drawable_images.is_drawable(path)
    assert drawable_images.is_data_drawable(path.read_bytes())


@pytest.mark.parametrize(
    ("outer", "encode"),
    [
        (Name.FlateDecode, zlib.compress),
        (Name.ASCII85Decode, lambda data: base64.a85encode(data) + b"~>"),
        (Name.ASCIIHexDecode, lambda data: data.hex().encode() + b">"),
    ],
)
def test_a_wrapped_picture_is_opened_first(pdf, outer, encode):
    image = pdf.make_stream(b"", ColorSpace=profile(pdf, 3))
    filters = Array([outer, Name.JPXDecode])
    image.write(encode(jpx("RGB")), filter=filters)
    assert drawable_images._has_drawable_images(pdf)

    # Açılamayan katman belgeyi denetlenemez yapar.
    image.write(jpx("RGB"), filter=Array([Name.LZWDecode, Name.JPXDecode]))
    assert not drawable_images._has_drawable_images(pdf)


def test_a_file_that_cannot_be_opened(tmp_path):
    """İstisna vermez; kilidi kalkan dosya yeniden denetlenir."""
    path = tmp_path / "belge.pdf"
    assert not drawable_images.is_drawable(path)

    encryption = pikepdf.Encryption(owner="sahip", user="parola")

    with pikepdf.new() as document:
        document.add_blank_page()
        document.save(path, encryption=encryption)

    assert drawable_images.is_drawable(path)

    def refuse(*_arguments):
        raise PermissionError

    path.write_bytes(b"metin, daha uzun")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(drawable_images.pikepdf, "open", refuse)
        assert not drawable_images.is_drawable(path)

    assert drawable_images.is_drawable(path)


def test_a_file_that_cannot_be_checked(tmp_path):
    """İçinde JPEG 2000 geçmeyen bozuk dosyayı çizim kütüphanesi reddeder."""
    path = tmp_path / "belge.pdf"

    for data, expected in (
        (b"metin", True),
        (b"/JPXDecode", False),
        (b"/J#50XDecode", False),
    ):
        path.write_bytes(data)
        assert drawable_images.is_drawable(path) is expected
        assert drawable_images.is_data_drawable(data) is expected


def test_a_changed_file_is_checked_again(tmp_path):
    path = tmp_path / "belge.pdf"
    path.write_bytes(b"metin")
    assert drawable_images.is_drawable(path)
    path.write_bytes(b"/JPXDecode metin")
    assert not drawable_images.is_drawable(path)


@pytest.fixture
def source(tmp_path):
    return write_document(tmp_path / "belge.pdf", text_page("Metin"))


def refuse(_source):
    return False


def test_an_undrawable_document_is_not_opened_for_editing(
    source, tmp_path, monkeypatch
):
    monkeypatch.setattr(pdf_document_editor, "is_drawable", refuse)

    with pytest.raises(DocumentRefusedError) as refused:
        open_session(source)

    assert refused.value.reason is DocumentRefusalReason.UNDRAWABLE
    # Dosya açık kalmaz.
    source.rename(tmp_path / "yeni.pdf")


def test_an_undrawable_document_cannot_be_added_to_an_open_one(
    source, tmp_path, monkeypatch
):
    other = write_document(tmp_path / "ikinci.pdf", text_page("Ikinci"))

    with open_session(source) as session:
        session.rotate_pages([0], 90)
        monkeypatch.setattr(pdf_document_editor, "is_drawable", refuse)

        with pytest.raises(PageEditError):
            session.insert_pages(other, [0], 1)

        monkeypatch.undo()
        # Açık belge ve kaydedilmemiş değişikliği yerindedir.
        assert session.can_undo and len(session.order) == 1
        session.save_as(tmp_path / "sonuc.pdf")


def test_an_undrawable_document_is_not_rendered(source, monkeypatch):
    monkeypatch.setattr(pdf_page_renderer, "is_drawable", refuse)

    with (
        pytest.raises(CompressionError),
        pdf_page_renderer.open_document(source),
    ):
        pass


def test_an_undrawable_page_is_not_enhanced(source, monkeypatch):
    monkeypatch.setattr(page_canvas, "is_data_drawable", refuse)

    with (
        pytest.raises(page_canvas.PageSkipped) as skipped,
        page_canvas._opened(source.read_bytes()),
    ):
        pass

    assert skipped.value.reason is SkipReason.UNREADABLE


def test_an_undrawable_document_is_not_converted(
    source, tmp_path, monkeypatch
):
    monkeypatch.setattr(pdf_to_image_service, "is_drawable", refuse)
    service = pdf_to_image_service.PdfToImageService()

    with pytest.raises(ValueError, match=r"belge\.pdf"):
        service.convert_to_jpg(source, tmp_path / "cikti", "sayfa")
