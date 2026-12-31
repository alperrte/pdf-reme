"""Birleştirme, bölme ve sayfa düzenlemede belge yapısının korunması."""

import pikepdf
import pytest
from editing_samples import edit_pages
from pikepdf import Array, Dictionary, Name, OutlineItem, Pdf, String

from pdf_reme.infrastructure.pdf.pdf_merge_service import PdfMergeService
from pdf_reme.infrastructure.pdf.pdf_split_service import PdfSplitService

WIDGET_RECT = (10, 10, 90, 30)


def make_document(path, pages=3, tag="A", attachment=False):
    """Sayfa n'de içerik, sonraki sayfaya adlı bağlantı ve form alanı."""
    pdf = Pdf.new()

    for number in range(1, pages + 1):
        page = pdf.add_blank_page(page_size=(100 + number, 200))
        page.obj.Contents = pdf.make_stream(
            f"% {tag}-{number}\n0 0 {number} 5 re f".encode()
        )

    names, fields = [], []

    for index, page in enumerate(pdf.pages):
        names += [
            String(f"sayfa{index + 1}"),
            Array([page.obj, Name.Fit]),
        ]
        link = Dictionary(
            Type=Name.Annot,
            Subtype=Name.Link,
            Rect=Array([0, 0, 20, 20]),
            Dest=String(f"sayfa{(index + 1) % pages + 1}"),
        )
        field = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Widget,
                FT=Name.Tx,
                T=String(f"alan{index + 1}"),
                V=String(f"{tag}{index + 1}"),
                Rect=Array(WIDGET_RECT),
                P=page.obj,
            )
        )
        fields.append(field)
        page.obj.Annots = Array([pdf.make_indirect(link), field])

    pdf.Root.Names = Dictionary(Dests=Dictionary(Names=Array(names)))
    pdf.Root.AcroForm = Dictionary(
        Fields=Array(fields), DA=String("/Helv 0 Tf")
    )

    with pdf.open_outline() as outline:
        for index in range(pages):
            outline.root.append(OutlineItem(f"{tag} Bölüm {index + 1}", index))

        web = Dictionary(S=Name.URI, URI=String("https://example.com"))
        outline.root.append(OutlineItem("Web", action=web))

    if attachment:
        pdf.attachments["ek.txt"] = b"ek dosya"

    pdf.docinfo[Name.Title] = String("Örnek belge")
    pdf.save(path)

    return path


def page_ids(pdf):
    return {page.obj.objgen: index for index, page in enumerate(pdf.pages)}


def link_targets(pdf):
    """Her sayfanın bağlantısının gittiği sayfa; hedefi yoksa None."""
    ids = page_ids(pdf)
    targets = []

    for page in pdf.pages:
        link = page.obj.Annots[0]
        destination = link.get(Name.Dest)
        assert Name.A not in link
        targets.append(
            None if destination is None else ids[destination[0].objgen]
        )

    return targets


def outline_of(pdf):
    with pdf.open_outline() as outline:
        ids = page_ids(pdf)
        return [
            (
                item.title,
                None
                if item.destination is None
                else ids[item.destination[0].objgen],
            )
            for item in outline.root
        ]


def field_values(pdf):
    return {
        str(field.T): str(field.V) for field in pdf.Root.AcroForm.Fields
    }


def contents_in(path):
    """Belgedeki bütün akışlar: sayfa ağacında görünmeyenler de dahil."""
    with pikepdf.open(path) as pdf:
        return b"".join(
            item.read_bytes()
            for item in pdf.objects
            if isinstance(item, pikepdf.Stream)
        )


def test_merge_keeps_links_fields_and_bookmarks_of_each_document(tmp_path):
    first = make_document(tmp_path / "bir.pdf", 3, "A")
    second = make_document(tmp_path / "iki.pdf", 2, "B")

    target = PdfMergeService().merge([first, second], tmp_path / "cikti.pdf")

    with pikepdf.open(target) as pdf:
        # İki belgede de "sayfa1" var; her bağlantı kendi belgesinde kalır.
        assert link_targets(pdf) == [1, 2, 0, 4, 3]
        assert outline_of(pdf) == [
            ("A Bölüm 1", 0),
            ("A Bölüm 2", 1),
            ("A Bölüm 3", 2),
            ("Web", None),
            ("B Bölüm 1", 3),
            ("B Bölüm 2", 4),
            ("Web", None),
        ]
        # Aynı adlı alanlar tek alan olsaydı değerleri karışırdı.
        assert field_values(pdf) == {
            "alan1": "A1",
            "alan2": "A2",
            "alan3": "A3",
            "alan1_2": "B1",
            "alan2_2": "B2",
        }


def test_same_file_can_be_merged_with_itself(tmp_path):
    source = make_document(tmp_path / "bir.pdf", 2, "A")

    target = PdfMergeService().merge([source, source], tmp_path / "cikti.pdf")

    with pikepdf.open(target) as pdf:
        assert link_targets(pdf) == [1, 0, 3, 2]
        assert len(field_values(pdf)) == 4


def test_extracted_pages_do_not_carry_the_other_pages(tmp_path):
    source = make_document(tmp_path / "bir.pdf", 4, "GIZLI", attachment=True)
    before = source.read_bytes()

    target = PdfSplitService().extract_pages(
        source, [2, 3], tmp_path / "cikti.pdf"
    )

    contents = contents_in(target)
    assert b"GIZLI-2" in contents and b"GIZLI-3" in contents
    assert b"GIZLI-1" not in contents and b"GIZLI-4" not in contents
    assert source.read_bytes() == before

    with pikepdf.open(target) as pdf:
        # 3. sayfanın bağlantısı çıktıda olmayan 4. sayfayaydı.
        assert link_targets(pdf) == [1, None]
        assert outline_of(pdf) == [
            ("GIZLI Bölüm 2", 0),
            ("GIZLI Bölüm 3", 1),
            ("Web", None),
        ]
        assert field_values(pdf) == {"alan2": "GIZLI2", "alan3": "GIZLI3"}
        # Ekler belgenin tamamına aittir; bir bölümüyle dışarı çıkmaz.
        assert len(pdf.attachments) == 0
        page_objects = [
            item
            for item in pdf.objects
            if isinstance(item, Dictionary) and item.get(Name.Type) == Name.Page
        ]
        assert len(page_objects) == 2


def test_reordered_document_keeps_everything(tmp_path):
    source = make_document(tmp_path / "bir.pdf", 3, "A", attachment=True)

    target = edit_pages(
        source,
        tmp_path / "cikti.pdf",
        lambda session, pages: session.move_pages(pages[2:], 0),
    )

    with pikepdf.open(target) as pdf:
        assert link_targets(pdf) == [1, 2, 0]
        assert outline_of(pdf)[:3] == [
            ("A Bölüm 1", 1),
            ("A Bölüm 2", 2),
            ("A Bölüm 3", 0),
        ]
        assert field_values(pdf) == {"alan1": "A1", "alan2": "A2", "alan3": "A3"}
        assert pdf.attachments["ek.txt"].get_file().read_bytes() == b"ek dosya"
        assert str(pdf.docinfo.Title) == "Örnek belge"


def test_duplicated_page_gets_its_own_field(tmp_path):
    source = make_document(tmp_path / "bir.pdf", 2, "A")

    target = edit_pages(
        source,
        tmp_path / "cikti.pdf",
        lambda session, pages: session.duplicate_pages(pages[:1]),
    )

    with pikepdf.open(target) as pdf:
        assert len(pdf.pages) == 3
        widgets = [page.obj.Annots[1].objgen for page in pdf.pages]
        assert len(set(widgets)) == 3


def test_hidden_layer_stays_hidden(tmp_path):
    source = make_document(tmp_path / "bir.pdf", 2, "A")
    other = make_document(tmp_path / "iki.pdf", 1, "B")

    with pikepdf.open(source, allow_overwriting_input=True) as pdf:
        layers = [
            pdf.make_indirect(Dictionary(Type=Name.OCG, Name=String(name)))
            for name in ("açık", "gizli")
        ]
        pdf.pages[0].obj.Resources = Dictionary(
            Properties=Dictionary(L0=layers[0], L1=layers[1])
        )
        pdf.Root.OCProperties = Dictionary(
            OCGs=Array(layers),
            D=Dictionary(BaseState=Name.OFF, ON=Array([layers[0]])),
        )
        pdf.save(source)

    target = PdfMergeService().merge([other, source], tmp_path / "cikti.pdf")

    with pikepdf.open(target) as pdf:
        config = pdf.Root.OCProperties
        assert [str(layer.Name) for layer in config.D.OFF] == ["gizli"]
        used = pdf.pages[1].obj.Resources.Properties
        assert used.L1.objgen == config.D.OFF[0].objgen


def test_signature_of_a_changed_document_is_removed(tmp_path):
    source = make_document(tmp_path / "bir.pdf", 2, "A")

    with pikepdf.open(source, allow_overwriting_input=True) as pdf:
        field = pdf.pages[0].obj.Annots[1]
        field.FT = Name.Sig
        field.V = pdf.make_indirect(
            Dictionary(Type=Name.Sig, Contents=String("imza"))
        )
        pdf.Root.AcroForm.SigFlags = 3
        pdf.save(source)

    target = edit_pages(
        source,
        tmp_path / "cikti.pdf",
        lambda session, pages: session.move_pages(pages[1:], 0),
    )

    with pikepdf.open(target) as pdf:
        assert int(pdf.Root.AcroForm.get(Name.SigFlags, 0)) == 0
        assert not any(
            isinstance(item, Dictionary) and item.get(Name.Type) == Name.Sig
            for item in pdf.objects
        )


def test_blank_page_matches_the_visible_page(tmp_path):
    source = tmp_path / "bir.pdf"

    with Pdf.new() as pdf:
        page = pdf.add_blank_page(page_size=(600, 800))
        page.obj.CropBox = Array([100, 100, 400, 300])
        page.obj.Rotate = 90
        pdf.save(source)

    target = edit_pages(
        source,
        tmp_path / "cikti.pdf",
        lambda session, pages: session.insert_blank_page(1),
    )

    with pikepdf.open(target) as pdf:
        assert [float(value) for value in pdf.pages[1].mediabox] == [
            0,
            0,
            200,
            300,
        ]


def test_document_opening_without_a_password_is_still_encrypted(tmp_path):
    source = tmp_path / "korumali.pdf"

    with Pdf.new() as pdf:
        pdf.add_blank_page()
        pdf.save(source, encryption=pikepdf.Encryption(owner="sahip", user=""))

    # Çıktı şifresiz olurdu: koruma sessizce kalkmamalı.
    with pytest.raises(ValueError, match="[Şş]ifreli"):
        PdfSplitService().extract_pages(source, [1], tmp_path / "cikti.pdf")

    assert not (tmp_path / "cikti.pdf").exists()


def test_cyclic_structures_do_not_hang(tmp_path):
    source = make_document(tmp_path / "bir.pdf", 2, "A")

    with pikepdf.open(source, allow_overwriting_input=True) as pdf:
        field = pdf.Root.AcroForm.Fields[0]
        parent = pdf.make_indirect(Dictionary(T=String("döngü")))
        parent.Kids = Array([parent, field])
        pdf.Root.AcroForm.Fields = Array([parent])
        pdf.Root.Outlines.First.Next = pdf.Root.Outlines.First
        pdf.save(source)

    target = edit_pages(
        source,
        tmp_path / "cikti.pdf",
        lambda session, pages: session.rotate_pages(pages[:1], 90),
    )

    with pikepdf.open(target) as pdf:
        assert int(pdf.pages[0].obj.Rotate) == 90
