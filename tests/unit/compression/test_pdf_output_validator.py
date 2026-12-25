import zlib
from decimal import Decimal
from io import BytesIO

import pikepdf
import pytest
from pikepdf import (
    Array,
    AttachedFileSpec,
    Dictionary,
    Name,
    OutlineItem,
    Pdf,
    Stream,
    String,
)
from PIL import Image

from pdf_reme.application.compression.errors import (
    CompressionError,
    CompressionErrorReason,
)
from pdf_reme.application.compression.plan import (
    ImageCompressionAction,
    ImageCompressionPlan,
    PdfCompressionPlan,
)
from pdf_reme.infrastructure.pdf.pdf_output_validator import (
    PdfOutputValidator,
)
from pdf_reme.infrastructure.pdf.pdf_structure_compression_engine import (
    PdfStructureCompressionEngine,
)

SIZE = (200, 100)
XMP = (
    b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    b'<rdf:Description rdf:about="" '
    b'xmlns:pdf="http://ns.adobe.com/pdf/1.3/" pdf:PDFVersion="1.3"/>'
    b"</rdf:RDF></x:xmpmeta>"
    b'<?xpacket end="w"?>'
)


def _jpeg(size=SIZE, mode="RGB", color=(200, 60, 40)):
    image = Image.new(mode, size, color if mode == "RGB" else 90)
    image.paste(0, (0, 0, size[0] // 2, size[1]))
    output = BytesIO()
    image.save(output, format="JPEG", quality=95)

    return output.getvalue()


def _image(pdf):
    stream = Stream(pdf, _jpeg())
    stream.Type = Name.XObject
    stream.Subtype = Name.Image
    stream.Width, stream.Height = SIZE
    stream.ColorSpace = Name.DeviceRGB
    stream.BitsPerComponent = 8
    stream.Filter = Name.DCTDecode

    return pdf.make_indirect(stream)


def _annotation(pdf, subtype, **entries):
    return pdf.make_indirect(
        Dictionary(
            Type=Name.Annot,
            Subtype=subtype,
            Rect=[10, 10, 100, 30],
            **entries,
        )
    )


def _rich_pdf(path):
    pdf = Pdf.new()
    font = pdf.make_indirect(
        Dictionary(
            Type=Name.Font,
            Subtype=Name.Type1,
            BaseFont=Name.Helvetica,
        )
    )
    layer = pdf.make_indirect(
        Dictionary(Type=Name.OCG, Name=String("Katman"))
    )
    shared, single = _image(pdf), _image(pdf)

    for number, image in enumerate((shared, shared, single), start=1):
        content = (
            f"/OC /L1 BDC BT /F1 12 Tf 40 700 Td (Sayfa {number}) Tj ET "
            "EMC q 300 0 0 200 20 400 cm /Im1 Do Q"
        )
        page = Dictionary(
            Type=Name.Page,
            MediaBox=[0, 0, 600, 800],
            Resources=Dictionary(
                Font=Dictionary(F1=font),
                XObject=Dictionary(Im1=image),
                Properties=Dictionary(L1=layer),
            ),
            Contents=pdf.make_stream(content.encode()),
        )
        pdf.pages.append(pikepdf.Page(page))

    first, second, third = (page.obj for page in pdf.pages)
    second.CropBox = Array([10, 20, 580, 750])
    second.Rotate = 90

    field = pdf.make_indirect(
        Dictionary(FT=Name.Tx, T=String("ad"), V=String("deger"))
    )
    widget = _annotation(pdf, Name.Widget, Parent=field, P=second)
    field.Kids = Array([widget])
    pdf.Root.AcroForm = Dictionary(Fields=Array([field]))

    first.Annots = Array(
        [
            _annotation(pdf, Name.Link, Dest=Array([third, Name.Fit])),
            _annotation(
                pdf,
                Name.Link,
                A=Dictionary(
                    S=Name.URI,
                    URI=String("https://example.com/belge"),
                ),
            ),
        ]
    )
    second.Annots = Array([widget])
    third.Annots = Array(
        [_annotation(pdf, Name.Text, Contents=String("Not metni"))]
    )

    with pdf.open_outline() as outline:
        chapter = OutlineItem("Birinci", 0)
        chapter.children.append(OutlineItem("Alt", 2))
        outline.root.extend([chapter, OutlineItem("İkinci", 1)])

    pdf.Root.Metadata = pdf.make_stream(
        XMP,
        Type=Name.Metadata,
        Subtype=Name.XML,
    )
    pdf.trailer.Info = pdf.make_indirect(
        Dictionary(Title=String("Başlık"), Author=String("Yazar"))
    )
    pdf.Root.OCProperties = Dictionary(
        OCGs=Array([layer]),
        D=Dictionary(Order=Array([layer])),
    )
    pdf.attachments["ek.txt"] = AttachedFileSpec(pdf, b"gomulu dosya")

    tree = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
    element = pdf.make_indirect(
        Dictionary(
            Type=Name.StructElem,
            S=Name.P,
            P=tree,
            Pg=first,
            K=0,
        )
    )
    tree.K = Array([element])
    tree.ParentTree = pdf.make_indirect(
        Dictionary(Nums=Array([0, Array([element])]))
    )
    pdf.Root.StructTreeRoot = tree
    pdf.Root.MarkInfo = Dictionary(Marked=True)

    pdf.save(path, fix_metadata_version=False)

    return path


def _resave(source, target, damage=None, **save_options):
    """Motorun kaydetme biçimiyle, istenirse bozarak aday üretir."""
    options = {
        "object_stream_mode": pikepdf.ObjectStreamMode.generate,
        "fix_metadata_version": False,
        **save_options,
    }

    with pikepdf.open(source) as pdf:
        assert pdf.pages

        if damage is not None:
            damage(pdf)

        pdf.save(target, **options)

    return target


def _image_ids(source, *page_indexes):
    with pikepdf.open(source) as pdf:
        return {
            pdf.pages[index].Resources.XObject.Im1.objgen
            for index in page_indexes
        }


@pytest.fixture
def source(tmp_path):
    return _rich_pdf(tmp_path / "source.pdf")


def _assert_rejected(source, candidate, message, changed=()):
    with pytest.raises(CompressionError, match=message) as error:
        PdfOutputValidator().validate_structure(source, candidate, changed)

    assert error.value.reason == CompressionErrorReason.OUTPUT_INVALID
    assert str(source.parent) not in str(error.value)


def _validate(source, candidate, changed=()):
    PdfOutputValidator().validate_structure(source, candidate, changed)


def test_resaved_document_is_accepted(source, tmp_path):
    candidate = _resave(source, tmp_path / "candidate.pdf")

    _validate(source, candidate)


def test_engine_output_with_changed_images_is_accepted(source, tmp_path):
    with pikepdf.open(source) as pdf:
        images = []

        for index in (0, 2):
            number, generation = pdf.pages[index].Resources.XObject.Im1.objgen
            images.append(
                ImageCompressionPlan(
                    object_id=f"{number} {generation} R",
                    action=ImageCompressionAction.DOWNSAMPLE,
                    source_width_px=SIZE[0],
                    source_height_px=SIZE[1],
                    target_width_px=100,
                    target_height_px=50,
                    source_dpi=300.0,
                    target_dpi=150.0,
                    target_quality=60,
                    reason="test",
                )
            )

    result = PdfStructureCompressionEngine().apply(
        source,
        tmp_path / "output.pdf",
        PdfCompressionPlan(images=tuple(images)),
    )

    assert result.resized_image_count == 2

    with pikepdf.open(result.output_path) as pdf:
        assert pdf.Root.Metadata.read_bytes() == XMP


def _outline_items(pdf):
    first = pdf.Root.Outlines.First

    return first, first.Next


def _drop_bookmark(pdf):
    first, _ = _outline_items(pdf)
    del first["/Next"]
    pdf.Root.Outlines.Last = first


def _retarget_bookmark(pdf):
    first, _ = _outline_items(pdf)
    first.Dest = Array([pdf.pages[1].obj, Name.Fit])


def _rename_bookmark(pdf):
    _outline_items(pdf)[0].Title = String("Başka")


def _retarget_link(pdf):
    pdf.pages[0].Annots[0].Dest = Array([pdf.pages[1].obj, Name.Fit])


def _change_uri(pdf):
    pdf.pages[0].Annots[1].A.URI = String("https://example.org")


def _drop_annotation(pdf):
    del pdf.pages[0].Annots[1]


def _drop_form_field(pdf):
    pdf.Root.AcroForm.Fields = Array([])


def _change_form_value(pdf):
    pdf.Root.AcroForm.Fields[0].V = String("baska")


def _change_font(pdf):
    pdf.pages[0].Resources.Font.F1.BaseFont = Name.Courier


def _change_content(pdf):
    pdf.pages[0].Contents.write(b"q Q")


def _break_content_syntax(pdf):
    pdf.pages[0].Contents.write(b"q ] Q")


def _drop_xmp(pdf):
    del pdf.Root.Metadata


def _drop_info(pdf):
    del pdf.trailer["/Info"]


def _change_info(pdf):
    pdf.trailer.Info.Title = String("Başka")


def _drop_attachment(pdf):
    del pdf.attachments["ek.txt"]


def _hide_layer(pdf):
    layer = pdf.Root.OCProperties.OCGs[0]
    pdf.Root.OCProperties.D.OFF = Array([layer])


def _change_structure_tree(pdf):
    pdf.Root.StructTreeRoot.K[0].S = Name.H1


def _integer_to_real(pdf):
    pdf.Root.StructTreeRoot.K[0].K = Decimal("0.0")


def _integer_to_boolean(pdf):
    pdf.Root.StructTreeRoot.K[0].K = False


def _copy_shared_image(pdf):
    image = pdf.pages[0].Resources.XObject.Im1
    copy = pdf.make_stream(image.read_raw_bytes())

    for key, value in image.stream_dict.items():
        if key != "/Length":
            copy[key] = value

    pdf.pages[1].Resources.XObject.Im1 = copy


def _inline_font(pdf):
    font = pdf.pages[0].Resources.Font.F1
    pdf.pages[0].Resources.Font.F1 = Dictionary(dict(font.items()))


def _set_page(index, **entries):
    def damage(pdf):
        for key, value in entries.items():
            pdf.pages[index].obj[Name("/" + key)] = value

    return damage


def _swap_pages(pdf):
    pdf.pages[0], pdf.pages[2] = pdf.pages[2], pdf.pages[0]


def _drop_page(pdf):
    del pdf.pages[2]


DAMAGES = {
    "missing_page": (_drop_page, "sayfa yapısı"),
    "page_order": (_swap_pages, "içerik"),
    "media_box": (_set_page(0, MediaBox=[0, 0, 600, 700]), "sayfa yapısı"),
    "crop_box": (_set_page(1, CropBox=[0, 0, 500, 700]), "sayfa yapısı"),
    "rotate": (_set_page(1, Rotate=180), "sayfa yapısı"),
    "user_unit": (_set_page(0, UserUnit=2), "sayfa yapısı"),
    "bookmark_removed": (_drop_bookmark, "yer imi"),
    "bookmark_renamed": (_rename_bookmark, "yer imi"),
    "bookmark_target": (_retarget_bookmark, "yer imi"),
    "link_target": (_retarget_link, "annotation/bağlantı"),
    "link_uri": (_change_uri, "annotation/bağlantı"),
    "annotation_removed": (_drop_annotation, "annotation/bağlantı"),
    "form_field_removed": (_drop_form_field, "form"),
    "form_value": (_change_form_value, "form"),
    "font": (_change_font, "font"),
    "font_no_longer_shared": (_inline_font, "font"),
    "content": (_change_content, "içerik"),
    "new_syntax_problem": (_break_content_syntax, "içerik"),
    "xmp_removed": (_drop_xmp, "metadata"),
    "info_removed": (_drop_info, "metadata"),
    "info_changed": (_change_info, "metadata"),
    "attachment_removed": (_drop_attachment, "diğer"),
    "layer_hidden": (_hide_layer, "diğer"),
    "structure_tree": (_change_structure_tree, "diğer"),
    "integer_to_real": (_integer_to_real, "diğer"),
    "integer_to_boolean": (_integer_to_boolean, "diğer"),
    "shared_image_copied": (_copy_shared_image, "görsel"),
}


@pytest.mark.parametrize("case", DAMAGES)
def test_damaged_candidate_is_rejected(source, tmp_path, case):
    damage, message = DAMAGES[case]
    candidate = _resave(source, tmp_path / "candidate.pdf", damage)

    _assert_rejected(source, candidate, message)


def _recolor(pdf):
    """Renk dönüşümünün dokunabildiği her girdiyi değiştirir."""
    first, second, _ = pdf.pages
    first.Contents = pdf.make_stream(b"0.3 g 0 0 9 9 re f")
    first.obj.Resources = Dictionary()
    first.obj.Group = Dictionary(S=Name.Transparency, CS=Name.DeviceGray)

    for note in (*first.Annots, second.Annots[0]):
        note.C = Array([0.3])
        note.MK = Dictionary(BG=Array([1]))
        note.DA = String("/F1 12 Tf 0 g")
        note.AP = Dictionary(N=pdf.make_stream(b"0 g 0 0 9 9 re f"))

    pdf.Root.StructTreeRoot.K[0].Stm = pdf.make_stream(b"0 g")


def _add_form_to_structure(pdf):
    pdf.Root.StructTreeRoot.K[0].Stm = pdf.make_stream(b"1 0 0 rg")
    pdf.pages[0].obj.Thumb = _image(pdf)


@pytest.fixture
def tagged(source, tmp_path):
    return _resave(source, tmp_path / "tagged.pdf", _add_form_to_structure)


def test_recolored_document_is_accepted(tagged, tmp_path):
    def recolor(pdf):
        _recolor(pdf)
        del pdf.pages[0].obj["/Thumb"]

    candidate = _resave(tagged, tmp_path / "candidate.pdf", recolor)

    PdfOutputValidator().validate_recolored(tagged, candidate)
    # Aynı değişiklikler sıkıştırmada hâlâ hatadır.
    with pytest.raises(CompressionError):
        _validate(tagged, candidate)


def _change_annotation_place(pdf):
    pdf.pages[0].Annots[0].Rect = Array([0, 0, 9, 9])


def _drop_structure_tree(pdf):
    del pdf.Root["/StructTreeRoot"]


@pytest.mark.parametrize(
    "damage",
    [
        _drop_bookmark,
        _retarget_link,
        _change_uri,
        _drop_annotation,
        _change_annotation_place,
        _drop_form_field,
        _change_form_value,
        _drop_xmp,
        _change_info,
        _drop_attachment,
        _hide_layer,
        _change_structure_tree,
        _drop_structure_tree,
        _swap_pages,
        _drop_page,
        _break_content_syntax,
    ],
)
def test_other_changes_of_a_recolored_document_are_rejected(
    tagged, tmp_path, damage
):
    def recolor(pdf):
        _recolor(pdf)
        damage(pdf)

    candidate = _resave(tagged, tmp_path / "candidate.pdf", recolor)

    with pytest.raises(CompressionError) as error:
        PdfOutputValidator().validate_recolored(tagged, candidate)

    assert error.value.reason == CompressionErrorReason.OUTPUT_INVALID


def _reencode(data=None, size=(100, 50), **entries):
    def damage(pdf):
        image = pdf.pages[0].Resources.XObject.Im1
        image.write(
            data if data is not None else _jpeg((100, 50)),
            filter=Name.DCTDecode,
        )
        image.Width, image.Height = size

        for key, value in entries.items():
            image[Name("/" + key)] = value

    return damage


def test_planned_image_may_be_reencoded(source, tmp_path):
    candidate = _resave(source, tmp_path / "candidate.pdf", _reencode())

    _validate(source, candidate, _image_ids(source, 0))
    _assert_rejected(source, candidate, "görsel")
    _assert_rejected(source, candidate, "görsel", _image_ids(source, 2))


BAD_IMAGES = {
    "upscaled": _reencode(_jpeg((400, 200)), (400, 200)),
    "truncated_jpeg": _reencode(_jpeg((100, 50))[:-20]),
    "not_a_jpeg": _reencode(b"jpeg degil"),
    "size_differs_from_jpeg": _reencode(size=(90, 50)),
    "component_count": _reencode(_jpeg((100, 50), "L")),
    "color_space": _reencode(
        _jpeg((100, 50), "L"),
        ColorSpace=Name.DeviceGray,
    ),
    "decode": _reencode(Decode=Array([1, 0, 1, 0, 1, 0])),
    "new_entry": _reencode(Interpolate=True),
}


@pytest.mark.parametrize("case", BAD_IMAGES)
def test_invalid_reencoded_image_is_rejected(source, tmp_path, case):
    candidate = _resave(source, tmp_path / "candidate.pdf", BAD_IMAGES[case])

    _assert_rejected(source, candidate, "görsel", _image_ids(source, 0))


@pytest.mark.parametrize("password", ["", "parola"])
def test_encrypted_candidate_is_rejected(source, tmp_path, password):
    candidate = _resave(
        source,
        tmp_path / "candidate.pdf",
        encryption=pikepdf.Encryption(owner="sahip", user=password),
    )

    _assert_rejected(source, candidate, "şifreli|doğrulanamadı")


def test_unopenable_candidate_is_rejected(source, tmp_path):
    candidate = tmp_path / "candidate.pdf"
    candidate.write_bytes(b"pdf degil")

    _assert_rejected(source, candidate, "doğrulanamadı")


def _break_xref(path):
    data = path.read_bytes()
    path.write_bytes(
        data[: data.rindex(b"startxref")] + b"startxref\n7\n%%EOF\n"
    )


def test_new_syntax_warning_is_rejected(source, tmp_path):
    candidate = _resave(source, tmp_path / "candidate.pdf")
    _break_xref(candidate)

    _assert_rejected(source, candidate, "sözdizimi")


def test_warning_already_in_source_is_accepted(source, tmp_path):
    _break_xref(source)
    candidate = _resave(source, tmp_path / "candidate.pdf")

    _validate(source, candidate)


def _save_plain(pdf, path):
    pdf.save(
        path,
        compress_streams=False,
        static_id=True,
        object_stream_mode=pikepdf.ObjectStreamMode.disable,
        fix_metadata_version=False,
    )


def _patch(path, old, new):
    data = path.read_bytes()
    assert old in data and len(old) == len(new)
    path.write_bytes(data.replace(old, new))


def _compress(source, output):
    return PdfStructureCompressionEngine().apply(
        source,
        output,
        PdfCompressionPlan(images=()),
    )


def test_source_with_content_problem_is_accepted(tmp_path):
    pdf = Pdf.new()
    pdf.add_blank_page()
    pdf.pages[0].obj.Contents = pdf.make_stream(b"q ] Q")
    source = tmp_path / "source.pdf"
    pdf.save(source)

    _compress(source, tmp_path / "output.pdf")


def test_default_media_box_added_by_qpdf_is_accepted(tmp_path):
    pdf = Pdf.new()
    pdf.add_blank_page()
    source = tmp_path / "source.pdf"
    _save_plain(pdf, source)
    _patch(source, b"/MediaBox", b"/MediaBax")

    _compress(source, tmp_path / "output.pdf")

    with pikepdf.open(tmp_path / "output.pdf") as output:
        assert list(output.pages[0].obj.MediaBox) == [0, 0, 612, 792]


def test_rewritten_adobe_extension_is_accepted(tmp_path):
    pdf = Pdf.new()
    pdf.add_blank_page()
    pdf.Root.Extensions = Dictionary(
        ADBX=Dictionary(BaseVersion=Name("/1.7"), ExtensionLevel=3),
        ISO_=Dictionary(BaseVersion=Name("/2.0"), ExtensionLevel=1),
    )
    source = tmp_path / "source.pdf"
    _save_plain(pdf, source)
    _patch(source, b"/ADBX", b"/ADBE")
    output = tmp_path / "output.pdf"

    _compress(source, output)

    with pikepdf.open(output) as after:
        assert "/ADBE" not in after.Root.Extensions

    def drop_vendor_extension(pdf):
        del pdf.Root.Extensions["/ISO_"]

    damaged = _resave(
        source,
        tmp_path / "damaged.pdf",
        drop_vendor_extension,
    )

    _assert_rejected(source, damaged, "diğer")


def test_streams_recompressed_by_qpdf_are_accepted(tmp_path):
    pdf = Pdf.new()
    pdf.add_blank_page()
    content = b"q 1 0 0 1 0 0 cm Q " * 50
    pdf.pages[0].obj.Contents = pdf.make_stream(content)
    pdf.Root.Hex = pdf.make_stream(b"")
    pdf.Root.Hex.write(b"414243>", filter=Name.ASCIIHexDecode)
    source = tmp_path / "source.pdf"
    _save_plain(pdf, source)
    output = tmp_path / "output.pdf"

    _compress(source, output)

    with pikepdf.open(output) as after:
        assert after.pages[0].obj.Contents.Filter == Name.FlateDecode
        assert after.Root.Hex.Filter == Name.FlateDecode

    def change_recompressed(pdf):
        pdf.Root.Hex.write(b"ABD")

    damaged = _resave(source, tmp_path / "damaged.pdf", change_recompressed)

    _assert_rejected(source, damaged, "diğer")


def _cyclic_pdf(path, value):
    pdf = Pdf.new()
    pdf.add_blank_page()
    first = pdf.make_indirect(Dictionary(Value=value))
    second = pdf.make_indirect(Dictionary(Next=first))
    first.Next = second
    first.Self = first
    pdf.Root.Cycle = first
    pdf.save(path)

    return path


def test_cyclic_graph_terminates(tmp_path):
    source = _cyclic_pdf(tmp_path / "source.pdf", 1)

    _compress(source, tmp_path / "output.pdf")
    _assert_rejected(
        source,
        _cyclic_pdf(tmp_path / "candidate.pdf", 2),
        "diğer",
    )


def _deep_pdf(path, leaf):
    # qpdf 500 düzeyden derin nesneyi okuyamaz.
    value = Array([leaf])

    for _ in range(498):
        value = Array([value])

    pdf = Pdf.new()
    pdf.add_blank_page()
    pdf.Root.Deep = value
    pdf.save(path)

    return path


def test_deeply_nested_objects_are_compared(tmp_path):
    source = _deep_pdf(tmp_path / "source.pdf", 1)

    _compress(source, tmp_path / "output.pdf")
    _assert_rejected(
        source,
        _deep_pdf(tmp_path / "candidate.pdf", 2),
        "diğer",
    )


def test_non_utf8_names_are_compared(tmp_path):
    pdf = Pdf.new()
    pdf.add_blank_page()
    pdf.Root.Names_ = Dictionary(Gxxxrsel=Name("/Vxxxrsel"))
    source = tmp_path / "source.pdf"
    _save_plain(pdf, source)
    _patch(source, b"/Gxxxrsel", b"/G#f6rsel")
    _patch(source, b"/Vxxxrsel", b"/V#f6rsel")

    _compress(source, tmp_path / "output.pdf")

    def change_name(pdf):
        pdf.Root.Names_["/G\udcf6rsel"] = 1

    damaged = _resave(source, tmp_path / "damaged.pdf", change_name)

    _assert_rejected(source, damaged, "diğer")


def test_rejected_output_is_not_published(
    source,
    tmp_path,
    monkeypatch,
):
    save = pikepdf.Pdf.save

    def save_without_last_page(pdf, path, **options):
        del pdf.pages[-1]
        save(pdf, path, **options)

    monkeypatch.setattr(pikepdf.Pdf, "save", save_without_last_page)

    with pytest.raises(CompressionError, match="sayfa"):
        _compress(source, tmp_path / "output.pdf")

    assert list(tmp_path.iterdir()) == [source]


FLATE_WIDTH, FLATE_HEIGHT = 120, 80
FLATE_PIXELS = bytes(
    (x + y * 2 + channel * 40) % 256
    for y in range(FLATE_HEIGHT)
    for x in range(FLATE_WIDTH)
    for channel in range(3)
)


@pytest.fixture
def flate_pair(tmp_path):
    """Kayıpsız görsel içeren kaynak ve motorun predictor'lı çıktısı."""
    pdf = Pdf.new()
    image = Stream(pdf, b"")
    image.write(
        zlib.compress(FLATE_PIXELS, 1),
        filter=Name.FlateDecode,
    )
    image.Type = Name.XObject
    image.Subtype = Name.Image
    image.Width, image.Height = FLATE_WIDTH, FLATE_HEIGHT
    image.ColorSpace = Name.DeviceRGB
    image.BitsPerComponent = 8
    pdf.add_blank_page()
    pdf.pages[0].obj.Resources = Dictionary(XObject=Dictionary(Im1=image))
    source = tmp_path / "flate-source.pdf"
    _save_plain(pdf, source)
    output = tmp_path / "flate-output.pdf"
    _compress(source, output)

    return source, output


def test_recompressed_predictor_image_is_accepted(flate_pair):
    source, output = flate_pair

    with pikepdf.open(output) as pdf:
        image = pdf.pages[0].Resources.XObject.Im1
        assert image.DecodeParms.Predictor == 15
        assert image.read_bytes() == FLATE_PIXELS

    _validate(source, output)


def test_empty_lzw_content_is_accepted(tmp_path):
    """qpdf, açılınca boş kalan eski akışı sıfır baytlık Flate yapar."""
    clear_and_end_codes = b"\x80\x40\x40"
    pdf = Pdf.new()
    pdf.add_blank_page()
    content = Stream(pdf, b"")
    content.write(clear_and_end_codes, filter=Name.LZWDecode)
    pdf.pages[0].obj.Contents = content
    source = tmp_path / "empty-content.pdf"
    _save_plain(pdf, source)
    output = tmp_path / "empty-content-output.pdf"
    _compress(source, output)

    with pikepdf.open(output) as saved:
        assert saved.pages[0].Contents.read_raw_bytes() == b""

    _validate(source, output)


def _rewrite(change_raw=None, **parameters):
    """Görselin ham baytlarını veya predictor tanımını bozar."""

    def damage(pdf):
        image = pdf.pages[0].Resources.XObject.Im1
        raw = image.read_raw_bytes()
        decode_parms = Dictionary(dict(image.DecodeParms.items()))

        for key, value in parameters.items():
            decode_parms[Name("/" + key)] = value

        image.write(
            raw if change_raw is None else change_raw(raw),
            filter=Name.FlateDecode,
            decode_parms=decode_parms,
        )

    return damage


def _drop_parameters(pdf):
    del pdf.pages[0].Resources.XObject.Im1.DecodeParms


def _corrupt_middle_byte(raw):
    middle = len(raw) // 2

    return raw[:middle] + bytes([raw[middle] ^ 0xFF]) + raw[middle + 1 :]


def _other_pixels(raw):
    data = bytearray(zlib.decompress(raw))
    data[-1] ^= 1

    return zlib.compress(bytes(data))


BAD_FLATE = {
    "missing_checksum": _rewrite(lambda raw: raw[:-4]),
    "truncated": _rewrite(lambda raw: raw[: len(raw) // 2]),
    "trailing_byte": _rewrite(lambda raw: raw + b"x"),
    "corrupted_byte": _rewrite(_corrupt_middle_byte),
    "one_bit_of_content": _rewrite(_other_pixels),
    "extra_row": _rewrite(
        lambda raw: zlib.compress(zlib.decompress(raw) + bytes(361)),
    ),
    "bomb": _rewrite(lambda raw: zlib.compress(bytes(4 * 1024 * 1024))),
    "wrong_predictor": _rewrite(Predictor=2),
    "wrong_columns": _rewrite(Columns=FLATE_WIDTH - 1),
    "missing_parameters": _drop_parameters,
}


@pytest.mark.parametrize("case", BAD_FLATE)
def test_damaged_recompressed_image_is_rejected(flate_pair, tmp_path, case):
    source, output = flate_pair
    candidate = _resave(output, tmp_path / "damaged.pdf", BAD_FLATE[case])

    _assert_rejected(source, candidate, "görsel|doğrulanamadı")
