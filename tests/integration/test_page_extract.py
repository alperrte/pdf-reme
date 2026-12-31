import pikepdf
import pytest
from pikepdf import Array, Dictionary, Name, String

from pdf_reme.infrastructure.pdf.editing.page_extract import extract_page
from tests.integration.page_content_samples import add_form, simple_font

_CONTENT = b"BT /F1 20 Tf 20 20 Td (ab) Tj ET"


def _snapshot(pdf):
    """Belgedeki her nesnenin yazımı; pikepdf `==` kullanılmaz."""
    return [
        (
            item.objgen,
            item.unparse(resolved=True),
            item.read_raw_bytes() if isinstance(item, pikepdf.Stream) else b"",
        )
        for item in pdf.objects
        if isinstance(item, pikepdf.Object)
    ]


def _add_page(pdf, content=_CONTENT, **entries):
    page = pdf.add_blank_page(page_size=(200, 200)).obj
    page.Resources = Dictionary(Font=Dictionary(F1=simple_font()))
    page.Contents = pdf.make_stream(content)

    for key, value in entries.items():
        page["/" + key] = value

    return page


def _inherit_from_parent(pdf, page):
    """Girdiler sayfadan üst düğüme taşınır."""
    pages = pdf.Root.Pages
    pages.MediaBox = Array([0, 0, 300, 400])
    pages.CropBox = Array([0, 0, 250, 350])
    pages.Rotate = 90
    pages.Resources = pdf.make_indirect(page.Resources)

    for key in ("/MediaBox", "/CropBox", "/Rotate", "/Resources"):
        if key in page:
            del page[key]


@pytest.mark.parametrize("reopened", [False, True])
def test_inherited_attributes_are_copied(tmp_path, reopened):
    with pikepdf.new() as pdf:
        _inherit_from_parent(pdf, _add_page(pdf))

        if reopened:
            pdf.save(tmp_path / "source.pdf")
        else:
            before = _snapshot(pdf)
            extract_page(pdf, 0, tmp_path / "page.pdf")

            assert _snapshot(pdf) == before

    if reopened:
        with pikepdf.open(tmp_path / "source.pdf") as pdf:
            extract_page(pdf, 0, tmp_path / "page.pdf")

    with pikepdf.open(tmp_path / "page.pdf") as extract:
        page = extract.pages[0]

        assert [int(value) for value in page.mediabox] == [0, 0, 300, 400]
        assert [int(value) for value in page.cropbox] == [0, 0, 250, 350]
        assert int(page.obj.Rotate) == 90
        assert "/F1" in page.obj.Resources.Font


def test_page_entries_and_annotations_are_kept(tmp_path):
    with pikepdf.new() as pdf:
        content = [pdf.make_stream(b"q"), pdf.make_stream(b"Q")]
        page = _add_page(pdf, Rotate=270, UserUnit=2)
        page.Contents = Array(content)
        appearance = pdf.make_stream(
            b"0 0 10 10 re f",
            Type=Name.XObject,
            Subtype=Name.Form,
            BBox=Array([0, 0, 10, 10]),
        )
        page.Annots = Array(
            [
                pdf.make_indirect(
                    Dictionary(
                        Type=Name.Annot,
                        Subtype=Name.Square,
                        Rect=Array([0, 0, 10, 10]),
                        AP=Dictionary(N=appearance),
                        P=page,
                    )
                )
            ]
        )
        extract_page(pdf, 0, tmp_path / "page.pdf")

    with pikepdf.open(tmp_path / "page.pdf") as extract:
        page = extract.pages[0].obj
        annotation = page.Annots[0]

        assert [item.read_bytes() for item in page.Contents] == [b"q", b"Q"]
        assert (int(page.Rotate), int(page.UserUnit)) == (270, 2)
        assert annotation.P.objgen == page.objgen
        assert annotation.AP.N.read_bytes() == b"0 0 10 10 re f"
        assert "/AcroForm" not in extract.Root


def test_nested_forms_are_copied_with_their_resources(tmp_path):
    with pikepdf.new() as pdf:
        page = _add_page(pdf, b"/Outer Do")
        outer = add_form(pdf, "/Outer", b"/Inner Do", owner=page)
        outer.Resources = Dictionary()
        add_form(pdf, "/Inner", _CONTENT, owner=outer)
        extract_page(pdf, 0, tmp_path / "page.pdf")

    with pikepdf.open(tmp_path / "page.pdf") as extract:
        outer = extract.pages[0].obj.Resources.XObject.Outer

        assert outer.Resources.XObject.Inner.read_bytes() == _CONTENT


def test_layers_stay_the_objects_the_page_refers_to(tmp_path):
    with pikepdf.new() as pdf:
        page = _add_page(pdf)
        layer = pdf.make_indirect(
            Dictionary(Type=Name.OCG, Name=String("layer"))
        )
        page.Resources.Properties = Dictionary(MC0=layer)
        pdf.Root.OCProperties = Dictionary(
            OCGs=Array([layer]), D=Dictionary(OFF=Array([layer]))
        )
        extract_page(pdf, 0, tmp_path / "page.pdf")

    with pikepdf.open(tmp_path / "page.pdf") as extract:
        used = extract.pages[0].obj.Resources.Properties.MC0
        layers = extract.Root.OCProperties

        assert used.objgen == layers.OCGs[0].objgen
        assert used.objgen == layers.D.OFF[0].objgen


def test_form_settings_travel_with_widgets(tmp_path):
    with pikepdf.new() as pdf:
        page = _add_page(pdf)
        widget = pdf.make_indirect(
            Dictionary(
                Type=Name.Annot,
                Subtype=Name.Widget,
                FT=Name.Tx,
                T=String("field"),
                Rect=Array([0, 0, 10, 10]),
            )
        )
        page.Annots = Array([widget])
        pdf.Root.AcroForm = Dictionary(
            Fields=Array([widget]),
            NeedAppearances=True,
            DA=String("/Helv 0 Tf"),
        )
        extract_page(pdf, 0, tmp_path / "page.pdf")

    with pikepdf.open(tmp_path / "page.pdf") as extract:
        form = extract.Root.AcroForm

        assert form.NeedAppearances is True
        assert str(form.DA) == "/Helv 0 Tf"


def test_links_to_other_pages_do_not_pull_them_in(tmp_path):
    with pikepdf.new() as pdf:
        page = _add_page(pdf)

        for _ in range(1000):
            _add_page(pdf, b"%" + b"x" * 1000)

        page.Annots = Array(
            [
                pdf.make_indirect(
                    Dictionary(
                        Type=Name.Annot,
                        Subtype=Name.Link,
                        Rect=Array([0, 0, 1, 1]),
                        Dest=Array([other.obj, Name.Fit]),
                    )
                )
                for other in list(pdf.pages)[1:]
            ]
        )
        pdf.Root.StructTreeRoot = pdf.make_indirect(
            Dictionary(Type=Name.StructTreeRoot)
        )
        extract_page(pdf, 0, tmp_path / "page.pdf")

    # Bin sayfanın içeriği bir milyon bayttan fazladır.
    assert (tmp_path / "page.pdf").stat().st_size < 300_000

    with pikepdf.open(tmp_path / "page.pdf") as extract:
        assert len(extract.pages) == 1
        assert "/StructTreeRoot" not in extract.Root
        assert sum(
            isinstance(item, pikepdf.Stream) for item in extract.objects
        ) == 1


def test_extract_is_deterministic_and_keeps_the_source(tmp_path):
    with pikepdf.new() as pdf:
        _add_page(pdf)
        _add_page(pdf)
        before = _snapshot(pdf)

        extract_page(pdf, 1, tmp_path / "first.pdf")
        extract_page(pdf, 1, tmp_path / "second.pdf")

        assert _snapshot(pdf) == before

    assert (tmp_path / "first.pdf").read_bytes() == (
        tmp_path / "second.pdf"
    ).read_bytes()
