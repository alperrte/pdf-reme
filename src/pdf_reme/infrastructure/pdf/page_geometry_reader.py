"""Sayfanın geometrisini domain modeline çevirir."""

import math

import pikepdf

from pdf_reme.domain.document.geometry import Box, Point
from pdf_reme.domain.document.page_geometry import PageGeometry
from pdf_reme.domain.document.values import DocumentValueError

_QUARTER_TURN = 90
_QUARTER_TURNS = 4


def read_page_geometry(page: pikepdf.Page) -> PageGeometry:
    """Hoşgörüsü V1'in `PageFrame` sınıfıyla aynıdır. Kutusu okunamayan veya
    görünen alanı olmayan sayfa DocumentValueError verir."""
    turns = (page.rotation // _QUARTER_TURN) % _QUARTER_TURNS

    return PageGeometry(
        media_box=_box(page, "mediabox"),
        crop_box=_box(page, "cropbox"),
        rotation=turns * _QUARTER_TURN,
        user_unit=_user_unit(page),
    )


def _box(page: pikepdf.Page, name: str) -> Box:
    try:
        # V1 mantıksal değeri 0 veya 1 okur; model ise sayı saymaz.
        left, bottom, right, top = (
            int(edge) if isinstance(edge, bool) else edge
            for edge in getattr(page, name)
        )
    except (pikepdf.PdfError, RuntimeError, TypeError, ValueError) as error:
        raise DocumentValueError("Sayfa kutusu dört sayı değil.") from error

    return Box.from_corners(Point(left, bottom), Point(right, top))


def _user_unit(page: pikepdf.Page) -> float:
    """Geçersiz değer, görüntüleyicilerdeki gibi 1 sayılır."""
    try:
        unit = float(page.obj.get("/UserUnit", 1))
    except (TypeError, ValueError):
        return 1.0

    return unit if math.isfinite(unit) and unit > 0 else 1.0
