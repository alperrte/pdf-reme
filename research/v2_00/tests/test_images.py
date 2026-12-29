import pikepdf
import pytest
from editing_poc import fixtures
from editing_poc.checks import OutputMismatch
from editing_poc.editing import EditRefused
from editing_poc.layout import find_text
from editing_poc.reader import read_page
from editing_poc.workflow import edit_image, edit_text


def red_image(pdf):
    return fixtures.checker_image(pdf, (220, 60, 20))


def drawn(path, page=0):
    """Sayfada çizilen her görselin yeri ve verisi."""
    with pikepdf.open(path) as pdf:
        return [
            (item.quad, pdf.get_object(item.resource).read_raw_bytes())
            for item in read_page(pdf, page).images
        ]


@pytest.fixture
def source(tmp_path):
    return fixtures.build(tmp_path / "source.pdf", fixtures.image_document)


# 0 ve 1 sayfada, 2 ve 3 aynı iç içe formun iki kullanımında.
@pytest.mark.parametrize("occurrence", range(4))
def test_replacing_one_use_of_a_shared_image(source, tmp_path, occurrence):
    output = tmp_path / "output.pdf"
    edit_image(source, output, 0, occurrence, image=red_image)
    before, after = drawn(source), drawn(output)

    assert [
        index for index, pair in enumerate(zip(before, after)) if pair[0] != pair[1]
    ] == [occurrence]
    assert after[occurrence][0] == before[occurrence][0]
    assert drawn(output, 1) == drawn(source, 1)


def test_moving_one_use_keeps_the_others(source, tmp_path):
    output = tmp_path / "output.pdf"
    edit_image(source, output, 0, 1, move=(1, 0, 0, 1, 40, -100))
    before, after = drawn(source), drawn(output)

    assert after[1][0][0] == pytest.approx((340, 500))
    assert [after[index] for index in (0, 2, 3)] == [
        before[index] for index in (0, 2, 3)
    ]


def test_image_moved_partly_under_another_image_is_not_published(
    source, tmp_path
):
    output = tmp_path / "output.pdf"

    with pytest.raises(OutputMismatch, match="yeni içerik görünmüyor"):
        edit_image(source, output, 0, 1, move=(1, 0, 0, 1, 40, -150))

    assert not output.exists()


def test_deleting_one_use_keeps_the_others(source, tmp_path):
    output = tmp_path / "output.pdf"
    edit_image(source, output, 0, 0)

    assert drawn(output) == drawn(source)[1:]
    assert drawn(output, 1) == drawn(source, 1)


def test_text_of_one_use_of_a_shared_form(source, tmp_path):
    output = tmp_path / "output.pdf"
    edit_text(source, output, 0, "ortak form", "tek form", occurrence=1)

    with pikepdf.open(output) as pdf:
        first, second = (read_page(pdf, page).glyphs for page in (0, 1))

    assert len(find_text(first, "ortak form")) == 1
    assert len(find_text(first, "tek form")) == 1
    assert len(find_text(second, "ortak form")) == 1


def test_missing_occurrence_is_refused(source, tmp_path):
    output = tmp_path / "output.pdf"

    with pytest.raises(EditRefused):
        edit_image(source, output, 0, 9)

    assert not output.exists()


@pytest.mark.parametrize(
    "move", [(1, 0, 0, 1, 2000, 0), (1, 0, 0, 1, 0, -5000)]
)
def test_image_moved_off_the_page_is_not_published(source, tmp_path, move):
    output = tmp_path / "output.pdf"

    with pytest.raises(OutputMismatch, match="görünen alan"):
        edit_image(source, output, 0, 1, move=move)

    assert not output.exists()


def test_image_cannot_leave_its_form(tmp_path):
    def document(pdf):
        form = pdf.make_stream(
            b"q 100 0 0 100 100 500 cm /Im1 Do Q",
            Type=pikepdf.Name.XObject,
            Subtype=pikepdf.Name.Form,
            BBox=pikepdf.Array([100, 500, 200, 600]),
            Resources=pikepdf.Dictionary(
                XObject=pikepdf.Dictionary(Im1=red_image(pdf))
            ),
        )
        fixtures.add_page(pdf, b"/Fm0 Do", XObject=pikepdf.Dictionary(Fm0=form))

    source = fixtures.build(tmp_path / "source.pdf", document)
    output = tmp_path / "output.pdf"

    with pytest.raises(OutputMismatch, match="görünen alan"):
        edit_image(source, output, 0, 0, move=(1, 0, 0, 1, 250, 0))

    assert not output.exists()


def test_image_without_area_cannot_be_moved(tmp_path):
    def document(pdf):
        fixtures.add_page(
            pdf,
            b"q 0 0 0 0 100 500 cm /Im1 Do Q",
            XObject=pikepdf.Dictionary(Im1=red_image(pdf)),
        )

    source = fixtures.build(tmp_path / "source.pdf", document)

    with pytest.raises(EditRefused) as error:
        edit_image(source, tmp_path / "output.pdf", 0, 0, move=(1, 0, 0, 1, 5, 5))

    assert error.value.reason == "singular_matrix"
