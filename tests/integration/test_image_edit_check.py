"""Denetim, yazan koddan bağımsızdır: elle bozulmuş çıktı kabul edilmemeli."""

import pikepdf
import pytest
from pikepdf import Dictionary

from pdf_reme.application.editing.images import ImagePlacement
from pdf_reme.application.editing.refusal import (
    EditRefusalReason as Reason,
)
from pdf_reme.application.editing.refusal import EditRefusedError
from pdf_reme.domain.document.geometry import Box, Matrix
from pdf_reme.infrastructure.pdf.editing.image_edit_check import (
    ExpectedImage,
    check_image_edit,
)
from tests.integration.editing_samples import (
    add_page,
    core_font,
    make_form,
    write_document,
)
from tests.integration.image_samples import (
    BLUE,
    draw,
    image_object,
    quarters,
)


def at(name, *matrix):
    return draw(name, *matrix) + b"\n"


TEXT = b"BT /F1 14 Tf 1 0 0 1 60 700 Tm (Before) Tj ET\n"
OLD = (100, 0, 0, 100, 100, 400)
MOVED = (100, 0, 0, 100, 200, 300)
OTHER = at("Im1", 50, 0, 0, 50, 400, 600)
TAIL = b"/X1 Do\n"


def page(path, *parts, change=None):
    def build(pdf):
        item = add_page(
            pdf,
            b"".join(parts),
            xobjects={
                "Im0": image_object(pdf, quarters()),
                "Im1": image_object(pdf, quarters(BLUE)),
                "X1": make_form(pdf, b"0.5 g 300 100 80 80 re f"),
            },
            F1=core_font(),
        )

        if change is not None:
            change(pdf, item)

    return write_document(path, build)


def check(
    tmp_path,
    *parts,
    matrix=MOVED,
    crop=None,
    deleted=False,
    change=None,
    allows_covering=False,
):
    """`OLD` yerindeki görselin taşındığı söylenen çıktı."""
    before = page(
        tmp_path / "before.pdf",
        TEXT,
        at("Im0", *OLD),
        OTHER,
        TAIL,
    )
    after = page(tmp_path / "after.pdf", *parts, change=change)
    check_image_edit(
        before,
        after,
        0,
        None
        if deleted
        else ExpectedImage(ImagePlacement(Matrix(*matrix), crop)),
        allows_covering=allows_covering,
        check_cancelled=lambda: None,
    )


def test_the_wanted_results_are_accepted(tmp_path):
    check(tmp_path, TEXT, at("Im0", *MOVED), OTHER, TAIL)
    check(
        tmp_path,
        TEXT,
        b"q 100 0 0 100 100 400 cm  Q\n",
        OTHER,
        TAIL,
        deleted=True,
    )
    check(
        tmp_path,
        TEXT,
        b"q 100 0 0 100 200 300 cm 0 0 0.5 1 re W n /Im0 Do Q\n",
        OTHER,
        TAIL,
        crop=Box(0, 0, 0.5, 1),
    )


def other_data(pdf, page):
    page.Resources.XObject["/Im0"] = image_object(pdf, quarters(BLUE))


def other_font(_, page):
    page.Resources.Font.F1 = core_font("Courier")


def white_cover(pdf, page):
    page.Resources.XObject["/X1"] = make_form(
        pdf, b"0.5 g 300 100 80 80 re f 1 g 100 400 100 100 re f"
    )


def annotation(pdf, page):
    page.Annots = pikepdf.Array(
        [
            Dictionary(
                Type=pikepdf.Name.Annot,
                Subtype=pikepdf.Name.Square,
                Rect=pikepdf.Array([100, 400, 200, 500]),
            )
        ]
    )


@pytest.mark.parametrize(
    ("parts", "options"),
    [
        # Yanlış yere konmuş.
        ((TEXT, at("Im0", *OLD), OTHER, TAIL), {}),
        # Kırpma istenmemiş.
        (
            (
                TEXT,
                b"q 100 0 0 100 200 300 cm 0 0 .5 1 re W n /Im0 Do Q\n",
                OTHER,
                TAIL,
            ),
            {},
        ),
        # Öbür görsel taşınmış.
        (
            (TEXT, at("Im0", *OLD), at("Im1", *MOVED), TAIL),
            {},
        ),
        # Başka görsel de kaybolmuş.
        ((TEXT, at("Im0", *MOVED), TAIL), {}),
        # İki kez çizilmiş; eskisi yerinde kalmış.
        (
            (TEXT, at("Im0", *OLD), at("Im0", *MOVED), OTHER, TAIL),
            {},
        ),
        # Silinmiş yerine beyaz kutu çizilmiş.
        (
            (TEXT, b"1 g 100 400 100 100 re f\n", OTHER, TAIL),
            {"deleted": True},
        ),
        # Silinmemiş.
        ((TEXT, at("Im0", *OLD), OTHER, TAIL), {"deleted": True}),
        # Yanlış olan silinmiş.
        ((TEXT, at("Im0", *OLD), TAIL), {"deleted": True}),
        # Metin değişmiş, kaymış, silinmiş.
        (
            (
                TEXT.replace(b"Before", b"Behind"),
                at("Im0", *MOVED),
                OTHER,
                TAIL,
            ),
            {},
        ),
        (
            (
                TEXT.replace(b"700", b"699"),
                at("Im0", *MOVED),
                OTHER,
                TAIL,
            ),
            {},
        ),
        ((at("Im0", *MOVED), OTHER, TAIL), {}),
        # Durum dışarı sızmış.
        (
            (
                TEXT,
                b"100 0 0 100 200 300 cm /Im0 Do\n",
                OTHER,
                TAIL,
            ),
            {},
        ),
        # Araya boyama komutu girmiş.
        (
            (
                TEXT,
                b"q 100 0 0 100 200 300 cm /Im0 Do 0 0 1 1 re f Q\n",
                OTHER,
                TAIL,
            ),
            {},
        ),
        # Kaynaklar değişmiş.
        *(
            (
                (TEXT, at("Im0", *MOVED), OTHER, TAIL),
                {"change": change},
            )
            for change in (other_data, other_font, white_cover, annotation)
        ),
    ],
)
def test_wrong_results_are_refused(tmp_path, parts, options):
    """Kullanıcının örtme onayı bu kararları değiştirmez."""
    for allows_covering in (False, True):
        with pytest.raises(EditRefusedError) as refused:
            check(
                tmp_path, *parts, allows_covering=allows_covering, **options
            )

        assert refused.value.reasons <= {
            Reason.UNSELECTED_CONTENT_CHANGED,
            Reason.UNSELECTED_TEXT_CHANGED,
            Reason.IMAGE_MISMATCH,
            Reason.INVALID_OUTPUT,
        }


def test_an_image_under_everything_else_is_reported(tmp_path):
    """Yeni yerinde, sonradan çizilen kutunun altında kalıyor."""
    place = (60, 0, 0, 60, 310, 110)

    with pytest.raises(EditRefusedError) as refused:
        check(
            tmp_path,
            TEXT,
            at("Im0", *place),
            OTHER,
            TAIL,
            matrix=place,
            allows_covering=True,
        )

    assert refused.value.reasons == {Reason.HIDDEN_RESULT}
