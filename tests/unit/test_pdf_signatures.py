"""İmza biçimlerinin tespiti; veriler sentetik imza sözlükleridir."""

import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, String
from pypdf import PdfReader

from pdf_reme.application.compression.errors import (
    CompressionErrorReason,
    SourceRejectedError,
)
from pdf_reme.infrastructure.pdf.pdf_signatures import (
    find_detached_signature,
    has_signed_field,
)
from pdf_reme.infrastructure.pdf.pdf_source import open_compressible_source


def _signature(**changes) -> Dictionary:
    values = {
        "Type": Name.Sig,
        "Filter": Name("/Adobe.PPKLite"),
        "SubFilter": Name("/adbe.pkcs7.detached"),
        "ByteRange": Array([0, 10, 20, 10]),
        "Contents": String("imza"),
        **changes,
    }

    return Dictionary(
        **{key: value for key, value in values.items() if value is not None}
    )


def _add_field(pdf, value=None, **entries) -> None:
    field = Dictionary(
        Type=Name.Annot,
        Subtype=Name.Widget,
        FT=Name.Sig,
        T=String("Imza1"),
        Rect=Array([0, 0, 0, 0]),
        **entries,
    )

    if value is not None:
        field.V = pdf.make_indirect(value)

    pdf.Root.AcroForm = Dictionary(
        Fields=Array([pdf.make_indirect(field)]), SigFlags=3
    )


def _pades(pdf):
    _add_field(pdf, _signature(SubFilter=Name("/ETSI.CAdES.detached")))


def _doc_time_stamp(pdf):
    _add_field(
        pdf,
        _signature(
            Type=Name.DocTimeStamp, SubFilter=Name("/ETSI.RFC3161")
        ),
    )


def _certification(pdf):
    signature = pdf.make_indirect(
        _signature(
            Reference=Array(
                [
                    Dictionary(
                        Type=Name.SigRef,
                        TransformMethod=Name.DocMDP,
                        TransformParams=Dictionary(P=1, V=Name("/1.2")),
                    )
                ]
            )
        )
    )
    # Alan yok; imza yalnız /Perms üzerinden bulunur.
    pdf.Root.Perms = Dictionary(DocMDP=signature)


def _without_byte_range(pdf):
    _add_field(pdf, _signature(ByteRange=None, SubFilter=None))


def _without_type_and_byte_range(pdf):
    _add_field(pdf, _signature(ByteRange=None, Type=None))


def _without_contents(pdf):
    _add_field(pdf, _signature(ByteRange=None, Contents=None, Type=None))


SIGNED = {
    "pades": _pades,
    "doc-time-stamp": _doc_time_stamp,
    "doc-mdp": _certification,
    "no-byte-range": _without_byte_range,
    "no-type-no-byte-range": _without_type_and_byte_range,
    "no-contents": _without_contents,
}


def _empty_field(pdf):
    _add_field(pdf)


def _seeded_empty_field(pdf):
    _add_field(
        pdf,
        SV=Dictionary(Type=Name.SV, Filter=Name("/Adobe.PPKLite"), Ff=1),
        Lock=Dictionary(Type=Name.SigFieldLock, Action=Name.All),
    )


def _commented_page(pdf):
    pdf.pages[0].Annots = Array(
        [
            pdf.make_indirect(
                Dictionary(
                    Type=Name.Annot,
                    Subtype=Name.Text,
                    Rect=Array([0, 0, 10, 10]),
                    Contents=String("İmza burada olacak"),
                )
            )
        ]
    )


def _filled_text_field(pdf):
    pdf.Root.AcroForm = Dictionary(
        Fields=Array(
            [
                pdf.make_indirect(
                    Dictionary(FT=Name.Tx, T=String("Ad"), V=String("Sig"))
                )
            ]
        )
    )


UNSIGNED = {
    "empty-field": _empty_field,
    "seeded-empty-field": _seeded_empty_field,
    "comment": _commented_page,
    "text-field": _filled_text_field,
}


def _write(path, change):
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.pages[0].Contents = pdf.make_stream(b"q Q")
        change(pdf)
        pdf.save(path)

    return path


@pytest.mark.parametrize("change", SIGNED.values(), ids=SIGNED)
def test_signed_source_is_rejected(tmp_path, change):
    source = _write(tmp_path / "imzali.pdf", change)
    content = source.read_bytes()

    with pytest.raises(SourceRejectedError) as raised:
        open_compressible_source(source)

    assert raised.value.reason is CompressionErrorReason.SOURCE_SIGNED
    assert source.read_bytes() == content


@pytest.mark.parametrize("change", UNSIGNED.values(), ids=UNSIGNED)
def test_unsigned_source_is_accepted(tmp_path, change):
    source = _write(tmp_path / "imzasiz.pdf", change)

    open_compressible_source(source).close()

    assert not has_signed_field(PdfReader(source))


def test_signature_added_by_an_incremental_update_is_rejected(tmp_path):
    source = _write(tmp_path / "belge.pdf", _empty_field)

    with source.open("rb") as stream:
        reader = PdfReader(stream)
        size = reader.trailer["/Size"]
        field = reader.root_object["/AcroForm"]["/Fields"][0].indirect_reference
        previous = reader._startxref

    original = source.read_bytes()
    update = b""
    offsets = {}

    for number, body in (
        (
            field.idnum,
            (
                b"<</Type/Annot/Subtype/Widget/FT/Sig/T(Imza1)"
                b"/Rect[0 0 0 0]/V %d 0 R>>" % size
            ),
        ),
        (
            size,
            (
                b"<</Type/Sig/Filter/Adobe.PPKLite"
                b"/SubFilter/ETSI.CAdES.detached"
                b"/ByteRange[0 10 20 10]/Contents<00>>>"
            ),
        ),
    ):
        offsets[number] = len(original) + 1 + len(update)
        update += b"%d 0 obj\n%s\nendobj\n" % (number, body)

    start = len(original) + 1 + len(update)
    update += b"xref\n" + b"".join(
        b"%d 1\n%010d 00000 n \n" % item for item in sorted(offsets.items())
    )
    update += b"trailer\n<</Size %d/Root %d 0 R/Prev %d>>\n" % (
        size + 1,
        reader.trailer.raw_get("/Root").idnum,
        previous,
    )
    update += b"startxref\n%d\n%%%%EOF\n" % start
    source.write_bytes(original + b"\n" + update)

    with pytest.raises(SourceRejectedError) as raised:
        open_compressible_source(source)

    assert raised.value.reason is CompressionErrorReason.SOURCE_SIGNED
    assert has_signed_field(PdfReader(source))


@pytest.mark.parametrize(
    "change", [_pades, _doc_time_stamp, _certification]
)
def test_form_lookup_finds_signed_fields(tmp_path, change):
    source = _write(tmp_path / "imzali.pdf", change)

    assert has_signed_field(PdfReader(source))


def test_form_lookup_reads_nested_and_circular_fields(tmp_path):
    def circular(pdf, *, signed):
        parent = pdf.make_indirect(Dictionary(T=String("Grup")))
        child = pdf.make_indirect(Dictionary(Parent=parent, T=String("Alt")))
        child.Kids = Array([parent])
        parent.Kids = Array([child])

        if signed:
            child.V = pdf.make_indirect(_signature())

        pdf.Root.AcroForm = Dictionary(Fields=Array([parent]))

    for signed in (True, False):
        source = _write(
            tmp_path / f"{signed}.pdf",
            lambda pdf, signed=signed: circular(pdf, signed=signed),
        )

        assert has_signed_field(PdfReader(source)) is signed


@pytest.mark.parametrize("form", [3, "metin", [1, 2]])
def test_form_lookup_survives_a_damaged_form(tmp_path, form):
    source = _write(
        tmp_path / "bozuk.pdf",
        lambda pdf: setattr(pdf.Root, "AcroForm", Dictionary(Fields=form)),
    )

    assert not has_signed_field(PdfReader(source))


@pytest.mark.parametrize(
    "name", ["belge.pdf.p7s", "belge.p7s", "belge.pdf.sig", "belge.pdf.asc"]
)
def test_detached_signature_is_found_beside_the_document(tmp_path, name):
    (tmp_path / name).write_bytes(b"imza")

    assert find_detached_signature(tmp_path / "belge.pdf").name == name


def test_other_documents_signature_is_not_reported(tmp_path):
    (tmp_path / "belge2.pdf.p7s").write_bytes(b"imza")
    (tmp_path / "belge.txt").write_bytes(b"not")
    (tmp_path / "belge.pdf.p7s").mkdir()

    assert find_detached_signature(tmp_path / "belge.pdf") is None
