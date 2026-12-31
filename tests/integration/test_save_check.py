import pikepdf
import pytest
from pikepdf import Array, AttachedFileSpec, Dictionary, Name, OutlineItem, String

from pdf_reme.application.editing.refusal import (
    EditRefusalReason,
    EditRefusedError,
)
from pdf_reme.infrastructure.pdf.editing.page_extract import extract_page
from pdf_reme.infrastructure.pdf.editing.save_check import (
    VerifiedPage,
    check_saved_output,
)
from tests.integration.page_content_samples import simple_font

_EDITED = 1
_OLD_CONTENT = b"BT /F1 24 Tf 40 700 Td (Old words) Tj ET /Fm1 Do"
_NEW_CONTENT = b"BT /F1 24 Tf 40 700 Td (New words) Tj ET /Fm1 Do"
_FOOTER = b"BT /F1 10 Tf 40 40 Td (Footer) Tj ET"


def _font(pdf, base="/Helvetica"):
    return pdf.make_indirect(
        Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name(base))
    )


def _write_source(path, *, compress=False):
    """Üç sayfa; kaynak sözlüğü, form ve bir içerik akışı ortaktır."""
    with pikepdf.new() as pdf:
        for _ in range(3):
            pdf.add_blank_page(page_size=(600, 800))

        form = pdf.make_stream(
            b"0 0 1 rg 100 100 50 50 re f",
            Type=Name.XObject,
            Subtype=Name.Form,
            BBox=Array([0, 0, 600, 800]),
        )
        layer = pdf.make_indirect(
            Dictionary(Type=Name.OCG, Name=String("layer"))
        )
        hidden = pdf.make_indirect(
            Dictionary(Type=Name.OCG, Name=String("layer"))
        )
        resources = pdf.make_indirect(
            Dictionary(
                Font=Dictionary(F1=_font(pdf)),
                XObject=Dictionary(Fm1=form),
                Properties=Dictionary(MC0=layer),
                ProcSet=Array([Name.PDF, Name.Text]),
            )
        )
        footer = pdf.make_stream(_FOOTER)
        first, second, third = (page.obj for page in pdf.pages)

        for page in (first, second, third):
            page.Resources = resources

        first.Contents = Array([pdf.make_stream(_OLD_CONTENT), footer])
        second.Contents = Array([pdf.make_stream(_OLD_CONTENT), footer])
        third.Contents = footer

        link = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Link,
                Rect=Array([10, 10, 50, 50]),
                Dest=Array([third, Name.Fit]),
                P=first,
            )
        )
        widget = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Widget,
                FT=Name.Tx,
                T=String("name"),
                V=String("value"),
                Rect=Array([60, 10, 200, 40]),
                P=second,
            )
        )
        first.Annots = Array([link])
        second.Annots = Array([widget])
        pdf.Root.AcroForm = Dictionary(Fields=Array([widget]))
        pdf.Root.OCProperties = Dictionary(
            OCGs=Array([layer, hidden]),
            D=Dictionary(OFF=Array([hidden])),
        )
        pdf.Root.ViewerPreferences = Dictionary(HideToolbar=True)
        pdf.Root.Names = Dictionary(
            Dests=Dictionary(
                Names=Array([String("end"), Array([third, Name.Fit])])
            )
        )
        element = pdf.make_indirect(
            Dictionary(Type=Name.StructElem, S=Name.P, Pg=first, K=0)
        )
        pdf.Root.StructTreeRoot = pdf.make_indirect(
            Dictionary(Type=Name.StructTreeRoot, K=Array([element]))
        )

        with pdf.open_outline() as outline:
            outline.root.append(OutlineItem("Start", 0))
            outline.root.append(OutlineItem("End", 2))

        with pdf.open_metadata() as metadata:
            metadata["dc:title"] = "Sample"

        pdf.docinfo["/Author"] = "Sample author"
        pdf.attachments["note.txt"] = AttachedFileSpec(pdf, b"attached")
        pdf.save(path, compress_streams=compress)

    return path


def _edit(pdf):
    """Düzenleyen kodun yaptığı gibi: eski nesneler değişmez, sayfaya yeni
    akış ve yalnızca ad eklenmiş kaynak sözlüğü bağlanır."""
    page = pdf.pages[_EDITED].obj
    old = page.Resources
    footer = page.Contents[1]
    page.Contents = Array([pdf.make_stream(_NEW_CONTENT), footer])
    fonts = Dictionary(dict(old.Font.items()))
    fonts.F2 = _font(pdf, "/Courier")
    resources = Dictionary(dict(old.items()))
    resources.Font = fonts
    page.Resources = resources


def _save_edited(
    tmp_path, *, edit=_edit, sabotage=None, compress=False, **save_options
):
    """Sayfanın kopyası sabotajdan önce alınır: kopya doğrulanan haldir."""
    source = _write_source(tmp_path / "source.pdf", compress=compress)
    output = tmp_path / "output.pdf"
    extract = tmp_path / "extract.pdf"

    with pikepdf.open(source) as pdf:
        edit(pdf)
        extract_page(pdf, _EDITED, extract)

        if sabotage is not None:
            sabotage(pdf)

        pdf.save(output, fix_metadata_version=False, **save_options)

    return source, output, {_EDITED: VerifiedPage(extract)}


def _refusal(source, output, edited):
    with pytest.raises(EditRefusedError) as caught:
        check_saved_output(source, output, edited)

    (reason,) = caught.value.reasons

    return reason


@pytest.mark.parametrize("compress", [False, True])
def test_correct_edit_is_accepted(tmp_path, compress):
    check_saved_output(*_save_edited(tmp_path, compress=compress))


def test_plain_resave_is_accepted(tmp_path):
    source, output, _ = _save_edited(tmp_path, edit=lambda pdf: None)

    check_saved_output(source, output, {})


def test_resave_with_object_streams_is_accepted(tmp_path):
    check_saved_output(
        *_save_edited(
            tmp_path,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            recompress_flate=True,
            compress=True,
        )
    )


def test_page_listed_as_edited_without_a_change_is_accepted(tmp_path):
    check_saved_output(*_save_edited(tmp_path, edit=lambda pdf: None))


def test_inherited_page_attributes_are_accepted(tmp_path):
    source = tmp_path / "source.pdf"

    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.add_blank_page()
        pages = pdf.Root.Pages
        pages.MediaBox = Array([0, 0, 300, 400])
        pages.Rotate = 90
        pages.Resources = Dictionary(Font=Dictionary(F1=_font(pdf)))

        for page in pdf.pages:
            del page.obj["/MediaBox"]

            if "/Resources" in page.obj:
                del page.obj["/Resources"]

        pdf.save(source)

    output, extract = tmp_path / "output.pdf", tmp_path / "extract.pdf"

    with pikepdf.open(source) as pdf:
        page = pdf.pages[0].obj
        page.Contents = pdf.make_stream(b"BT /F1 20 Tf 20 20 Td (new) Tj ET")
        extract_page(pdf, 0, extract)
        pdf.save(output, fix_metadata_version=False)

    check_saved_output(source, output, {0: VerifiedPage(extract)})


def _other(pdf):
    return pdf.pages[2].obj


def _edited_page(pdf):
    return pdf.pages[_EDITED].obj


def _drop_page(pdf):
    del pdf.pages[2]


def _swap_pages(pdf):
    pdf.pages.append(pdf.pages[0])
    del pdf.pages[0]


def _change_stream_byte(pdf):
    stream = _other(pdf).Contents
    stream.write(_FOOTER.replace(b"Footer", b"Footes"))


def _change_shared_form(pdf):
    _other(pdf).Resources.XObject.Fm1.write(b"1 0 0 rg 100 100 50 50 re f")


def _swap_font(pdf):
    _other(pdf).Resources.Font.F1 = _font(pdf, "/Times-Roman")


def _change_shared_resources_in_place(pdf):
    _other(pdf).Resources.Font.F9 = _font(pdf)


def _copy_shared_stream(pdf):
    """İçeriği aynı, nesnesi farklı: ortaklık bozulmuş."""
    _other(pdf).Contents = pdf.make_stream(_FOOTER)


def _move_link(pdf):
    pdf.pages[0].obj.Annots[0].Dest[0] = pdf.pages[1].obj


def _move_named_destination(pdf):
    pdf.Root.Names.Dests.Names[1][0] = pdf.pages[0].obj


def _move_annotation_owner(pdf):
    _edited_page(pdf).Annots[0].P = pdf.pages[0].obj


def _remove_annotation(pdf):
    del pdf.pages[0].obj.Annots[0]


def _remove_annotation_of_edited_page(pdf):
    del _edited_page(pdf).Annots


def _change_field_value(pdf):
    pdf.Root.AcroForm.Fields[0].V = String("other")


def _rename_bookmark(pdf):
    pdf.Root.Outlines.First.Title = String("Begin")


def _move_bookmark(pdf):
    with pdf.open_outline() as outline:
        outline.root[1] = OutlineItem("End", 1)


def _change_metadata(pdf):
    metadata = pdf.Root.Metadata
    metadata.write(metadata.read_bytes().replace(b"Sample", b"Simple"))


def _change_info(pdf):
    pdf.docinfo["/Author"] = "Someone"


def _lose_attachment(pdf):
    del pdf.Root.Names["/EmbeddedFiles"]


def _change_attachment(pdf):
    pdf.attachments["note.txt"].get_file().obj.write(b"replaced")


def _change_viewer_preferences(pdf):
    pdf.Root.ViewerPreferences.HideToolbar = False


def _show_hidden_layer(pdf):
    """Ad ve tür aynı; hangi nesnenin kapalı olduğu değişir."""
    layers = pdf.Root.OCProperties
    layers.D.OFF = Array([layers.OCGs[0]])


def _drop_structure_tree(pdf):
    del pdf.Root.StructTreeRoot


def _add_catalog_entry(pdf):
    pdf.Root.OpenAction = Array([pdf.pages[0].obj, Name.Fit])


def _change_box(pdf):
    _other(pdf).MediaBox = Array([0, 0, 600, 801])


def _crop(pdf):
    _edited_page(pdf).CropBox = Array([0, 0, 500, 800])


def _rotate(pdf):
    _edited_page(pdf).Rotate = 90


def _change_user_unit(pdf):
    _other(pdf).UserUnit = 2


@pytest.mark.parametrize(
    ("sabotage", "reason"),
    [
        (_drop_page, EditRefusalReason.DOCUMENT_CHANGED),
        (_swap_pages, None),
        (_change_stream_byte, EditRefusalReason.UNSELECTED_CONTENT_CHANGED),
        (_change_shared_form, None),
        (_swap_font, None),
        (_change_shared_resources_in_place, None),
        (_copy_shared_stream, None),
        (_move_link, None),
        (_move_named_destination, EditRefusalReason.DOCUMENT_CHANGED),
        (_move_annotation_owner, None),
        (_remove_annotation, EditRefusalReason.DOCUMENT_CHANGED),
        (_remove_annotation_of_edited_page, None),
        (_change_field_value, EditRefusalReason.DOCUMENT_CHANGED),
        (_rename_bookmark, EditRefusalReason.DOCUMENT_CHANGED),
        (_move_bookmark, EditRefusalReason.DOCUMENT_CHANGED),
        (_change_metadata, EditRefusalReason.DOCUMENT_CHANGED),
        (_change_info, EditRefusalReason.DOCUMENT_CHANGED),
        (_lose_attachment, EditRefusalReason.DOCUMENT_CHANGED),
        (_change_attachment, EditRefusalReason.DOCUMENT_CHANGED),
        (_change_viewer_preferences, EditRefusalReason.DOCUMENT_CHANGED),
        (_show_hidden_layer, EditRefusalReason.DOCUMENT_CHANGED),
        (_drop_structure_tree, EditRefusalReason.DOCUMENT_CHANGED),
        (_add_catalog_entry, EditRefusalReason.DOCUMENT_CHANGED),
        (_change_box, EditRefusalReason.DOCUMENT_CHANGED),
        (_crop, EditRefusalReason.DOCUMENT_CHANGED),
        (_rotate, EditRefusalReason.DOCUMENT_CHANGED),
        (_change_user_unit, EditRefusalReason.DOCUMENT_CHANGED),
    ],
)
def test_change_outside_the_edit_is_refused(tmp_path, sabotage, reason):
    refused = _refusal(*_save_edited(tmp_path, sabotage=sabotage))

    # Nedeni nesnelerin gezilme sırasına bağlı olanlarda yalnızca ret aranır.
    assert reason is None or refused is reason


def _change_new_text(pdf):
    _edited_page(pdf).Contents[0].write(
        _NEW_CONTENT.replace(b"New words", b"Bad words")
    )


def _move_new_text(pdf):
    _edited_page(pdf).Contents[0].write(
        _NEW_CONTENT.replace(b"40 700", b"41 700")
    )


def _add_invisible_content(pdf):
    _edited_page(pdf).Contents.append(pdf.make_stream(b"q Q"))


def _add_extra_resource(pdf):
    _edited_page(pdf).Resources.Font.F3 = _font(pdf)


def _remove_added_resource(pdf):
    del _edited_page(pdf).Resources.Font.F2


def _remove_original_resource(pdf):
    del _edited_page(pdf).Resources["/ProcSet"]


def _replace_original_resource(pdf):
    _edited_page(pdf).Resources.Font.F1 = _font(pdf, "/Times-Roman")


@pytest.mark.parametrize(
    ("sabotage", "reason"),
    [
        (_change_new_text, EditRefusalReason.TEXT_MISMATCH),
        (_move_new_text, EditRefusalReason.UNSELECTED_CONTENT_CHANGED),
        (_add_invisible_content, EditRefusalReason.UNSELECTED_CONTENT_CHANGED),
        (_add_extra_resource, EditRefusalReason.UNSELECTED_CONTENT_CHANGED),
        (_remove_added_resource, EditRefusalReason.UNSELECTED_CONTENT_CHANGED),
        (
            _remove_original_resource,
            EditRefusalReason.UNSELECTED_CONTENT_CHANGED,
        ),
        (
            _replace_original_resource,
            EditRefusalReason.UNSELECTED_CONTENT_CHANGED,
        ),
    ],
)
def test_edited_page_must_be_the_verified_one(tmp_path, sabotage, reason):
    assert _refusal(*_save_edited(tmp_path, sabotage=sabotage)) is reason


@pytest.mark.parametrize(
    "change", [_remove_original_resource, _replace_original_resource]
)
def test_original_resource_must_survive_even_if_verified(tmp_path, change):
    """Kopya da aynı hatayı taşısa kaynakla karşılaştırma yakalar."""

    def edit(pdf):
        _edit(pdf)
        change(pdf)

    assert (
        _refusal(*_save_edited(tmp_path, edit=edit))
        is EditRefusalReason.UNSELECTED_CONTENT_CHANGED
    )


def test_edit_of_a_page_that_is_not_listed_is_refused(tmp_path):
    source, output, _ = _save_edited(tmp_path)

    assert (
        _refusal(source, output, {})
        is EditRefusalReason.UNSELECTED_CONTENT_CHANGED
    )


def test_listed_page_that_does_not_exist_is_refused(tmp_path):
    source, output, edited = _save_edited(tmp_path)

    assert (
        _refusal(source, output, {7: edited[_EDITED]})
        is EditRefusalReason.DOCUMENT_CHANGED
    )


def test_missing_output_is_refused(tmp_path):
    source = _write_source(tmp_path / "source.pdf")

    assert (
        _refusal(source, tmp_path / "absent.pdf", {})
        is EditRefusalReason.INVALID_OUTPUT
    )


@pytest.mark.parametrize("kept", [0.0, 0.3, 0.7, 0.99])
def test_truncated_output_is_refused(tmp_path, kept):
    source, output, edited = _save_edited(tmp_path)
    data = output.read_bytes()
    output.write_bytes(data[: int(len(data) * kept)])

    assert (
        _refusal(source, output, edited) is EditRefusalReason.INVALID_OUTPUT
    )


def test_damaged_content_stream_is_refused(tmp_path):
    source, output, edited = _save_edited(tmp_path, compress=True)

    with pikepdf.open(output, allow_overwriting_input=True) as pdf:
        stream = _other(pdf).Contents
        raw = stream.read_raw_bytes()
        stream.write(raw[: len(raw) // 2], filter=Name.FlateDecode)
        pdf.save(output, stream_decode_level=pikepdf.StreamDecodeLevel.none)

    assert isinstance(_refusal(source, output, edited), EditRefusalReason)


def test_encrypted_output_is_refused(tmp_path):
    source, output, edited = _save_edited(
        tmp_path, encryption=pikepdf.Encryption(owner="o", user="")
    )

    assert (
        _refusal(source, output, edited) is EditRefusalReason.INVALID_OUTPUT
    )


def test_cyclic_and_large_object_graph_is_walked_with_cancellation(tmp_path):
    source = tmp_path / "source.pdf"

    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        chain = [pdf.make_indirect(Dictionary()) for _ in range(5000)]

        for index, node in enumerate(chain):
            node.Next = chain[(index + 1) % len(chain)]
            node.Both = Array([node, chain[0]])

        pdf.Root.Chain = chain[0]
        pdf.save(source)

    output = tmp_path / "output.pdf"

    with pikepdf.open(source) as pdf:
        pdf.save(output)

    calls = []
    check_saved_output(
        source, output, {}, check_cancelled=lambda: calls.append(1)
    )

    assert len(calls) > 10


def test_nested_shared_objects_are_compared_once(tmp_path):
    source = tmp_path / "source.pdf"

    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        node = pdf.make_indirect(Dictionary(End=True))

        for _ in range(60):
            node = pdf.make_indirect(Array([node, node]))

        pdf.Root.Tree = node
        pdf.save(source)

    output = tmp_path / "output.pdf"

    with pikepdf.open(source) as pdf:
        pdf.save(output)

    check_saved_output(source, output, {})


class _Stopped(Exception):
    pass


def test_cancellation_is_passed_on(tmp_path):
    source, output, edited = _save_edited(tmp_path)

    def stop():
        raise _Stopped

    with pytest.raises(_Stopped):
        check_saved_output(source, output, edited, check_cancelled=stop)


def test_widget_appearance_and_type3_like_font_survive(tmp_path):
    """Ortak sayfa örneklerindeki gömülü ölçülü fontla da geçer."""
    source = tmp_path / "source.pdf"

    with pikepdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(200, 200)).obj
        page.Resources = Dictionary(Font=Dictionary(F1=simple_font()))
        page.Contents = pdf.make_stream(b"BT /F1 20 Tf 20 20 Td (ab) Tj ET")
        appearance = pdf.make_stream(
            b"1 0 0 rg 0 0 40 20 re f",
            Type=Name.XObject,
            Subtype=Name.Form,
            BBox=Array([0, 0, 40, 20]),
        )
        page.Annots = Array(
            [
                pdf.make_indirect(
                    Dictionary(
                        Type=Name.Annot,
                        Subtype=Name.Widget,
                        Rect=Array([60, 60, 100, 80]),
                        AP=Dictionary(N=appearance),
                    )
                )
            ]
        )
        pdf.save(source)

    output, extract = tmp_path / "output.pdf", tmp_path / "extract.pdf"

    with pikepdf.open(source) as pdf:
        pdf.pages[0].obj.Contents = pdf.make_stream(
            b"BT /F1 20 Tf 20 20 Td (ba) Tj ET"
        )
        extract_page(pdf, 0, extract)
        pdf.save(output)

    check_saved_output(source, output, {0: VerifiedPage(extract)})
