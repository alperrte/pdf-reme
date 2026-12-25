"""Bağlantı, form alanı ve notların, altlarındaki tarama ile taşınması."""

from dataclasses import dataclass

import numpy as np
import pikepdf
from pikepdf import Array, Dictionary, Stream

from pdf_reme.infrastructure.pdf.enhancement.page_content import copy_stream
from pdf_reme.infrastructure.pdf.enhancement.page_geometry import (
    IDENTITY_OPERANDS,
    Rect,
    bounds,
    matrix,
    operands,
    scaling,
    transform_points,
    translation,
)

# Annotation'ın sayfa koordinatı taşıyan nokta listeleri.
_POINT_KEYS = ("/QuadPoints", "/L", "/Vertices", "/CL")
_APPEARANCE_KEYS = ("/N", "/R", "/D")
# Hidden ve NoRotate bayrakları.
_NEVER_TURNED_FLAGS = 1 << 1 | 1 << 4
# Görünümü simge veya boş alan olanlar: konumları yeter.
_ICON_SUBTYPES = frozenset(
    {"/Link", "/Popup", "/Text", "/FileAttachment", "/Sound"}
)
# Görünümünü `_POINT_KEYS` ve InkList'ten çizenler.
_DRAWN_FROM_POINTS = frozenset(
    {
        "/Line",
        "/Ink",
        "/Polygon",
        "/PolyLine",
        "/Highlight",
        "/Underline",
        "/StrikeOut",
        "/Squiggly",
    }
)


@dataclass(frozen=True)
class MovedAnnotation:
    """Annotation ve alacağı değerler; `apply` çağrılana kadar değişmez."""

    annotation: Dictionary
    rect: list[float]
    values: dict[str, object]
    # Yeri taşındı, ama görünümü tarama ile dönmüyor.
    stays_upright: bool

    def apply(self) -> None:
        self.annotation["/Rect"] = Array(self.rect)

        for key, value in self.values.items():
            self.annotation[key] = value


def placed_annotations(page: pikepdf.Page) -> list[Dictionary]:
    return [
        annotation
        for annotation in page.obj.get("/Annots", [])
        if isinstance(annotation, Dictionary) and "/Rect" in annotation
    ]


def separate_annotations(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    seen: set[tuple[int, int]],
) -> None:
    """Önceki sayfalarla (`seen`) paylaşılan bağlantı ve notları kopyalar:
    her sayfanınki kendi taramasıyla taşınmalıdır."""
    annotations = page.obj.get("/Annots")

    if not isinstance(annotations, Array):
        return

    is_shared = annotations.is_indirect and annotations.objgen in seen
    is_changed = is_shared
    own = []
    used = {annotations.objgen} if annotations.is_indirect else set()

    for annotation in annotations:
        if isinstance(annotation, Dictionary):
            if annotation.is_indirect:
                is_copied = annotation.objgen in seen
                used.add(annotation.objgen)
            else:
                is_copied = is_shared

            if is_copied:
                annotation = pdf.make_indirect(Dictionary(annotation))
                is_changed = True

                if "/P" in annotation:
                    annotation["/P"] = page.obj

        own.append(annotation)

    if is_changed:
        page.obj["/Annots"] = Array(own)

    seen |= used


def moved_annotations(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    user: np.ndarray,
    scale: float,
) -> list[MovedAnnotation]:
    """`user`, taramanın kullanıcı uzayındaki dönüşümüdür."""
    return [
        _moved(pdf, annotation, user, scale)
        for annotation in placed_annotations(page)
    ]


def _moved(
    pdf: pikepdf.Pdf,
    annotation: Dictionary,
    user: np.ndarray,
    scale: float,
) -> MovedAnnotation:
    rect = bounds(
        np.reshape([float(v) for v in annotation["/Rect"]], (2, 2))
    )
    values: dict[str, object] = {
        key: Array(_moved_points(user, annotation[key]))
        for key in _POINT_KEYS
        if key in annotation
    }

    if "/InkList" in annotation:
        values["/InkList"] = Array(
            [
                Array(_moved_points(user, stroke))
                for stroke in annotation["/InkList"]
            ]
        )

    subtype = str(annotation.get("/Subtype", ""))
    is_turnable = (
        subtype not in _ICON_SUBTYPES
        and not int(annotation.get("/F", 0)) & _NEVER_TURNED_FLAGS
    )

    # Form alanı doldurulurken okuyucu görünümü dik olarak yeniden çizer.
    if is_turnable and subtype != "/Widget":
        turned = _turned_appearance(pdf, annotation, rect, user)

        if turned is not None:
            values["/AP"], corners = turned

            return MovedAnnotation(
                annotation,
                _rounded(
                    (corners.left, corners.bottom, corners.right, corners.top)
                ),
                values,
                stays_upright=False,
            )

    # Kutu eksenlere paralel kalır: merkezi taşınır, dönmez.
    center = transform_points(
        user, [((rect.left + rect.right) / 2, (rect.bottom + rect.top) / 2)]
    )[0]
    half = np.array((rect.width, rect.height)) / 2 * scale

    return MovedAnnotation(
        annotation,
        _rounded(np.concatenate((center - half, center + half))),
        values,
        stays_upright=is_turnable
        and rect.area > 0
        and subtype not in _DRAWN_FROM_POINTS,
    )


def _turned_appearance(
    pdf: pikepdf.Pdf,
    annotation: Dictionary,
    rect: Rect,
    user: np.ndarray,
) -> tuple[Dictionary, Rect] | None:
    """Taramayla dönen görünüm ve onu saran kutu. Okuyucu, görünümün
    dönmüş kutusunu Rect'e oturtur; ikisi eşit olduğunda ek ölçek kalmaz."""
    appearance = annotation.get("/AP")

    if not isinstance(appearance, Dictionary) or rect.area <= 0:
        return None

    turned = Dictionary(appearance)
    normal = appearance.get("/N")

    if isinstance(normal, Dictionary) and not isinstance(normal, Stream):
        normal = normal.get(str(annotation.get("/AS", "/Off")))

    if not isinstance(normal, Stream):
        return None

    placed = _placed_box(normal, rect, user)

    if placed is None:
        return None

    for key in _APPEARANCE_KEYS:
        if key not in appearance:
            continue

        states = appearance[key]

        if isinstance(states, Stream):
            turned[key] = _turned_stream(pdf, states, rect, user)
        elif isinstance(states, Dictionary):
            turned[key] = Dictionary(
                {
                    name: _turned_stream(pdf, state, rect, user)
                    if isinstance(state, Stream)
                    else state
                    for name, state in states.items()
                }
            )

    return turned, placed[1]


def _turned_stream(
    pdf: pikepdf.Pdf,
    form: Stream,
    rect: Rect,
    user: np.ndarray,
) -> Stream:
    placed = _placed_box(form, rect, user)

    if placed is None:
        return form

    copy = copy_stream(pdf, form)
    copy["/Matrix"] = Array(operands(placed[0]))

    return copy


def _placed_box(
    form: Stream,
    rect: Rect,
    user: np.ndarray,
) -> tuple[np.ndarray, Rect] | None:
    """Görünümün taşınmış dönüşümü ve sayfada kapladığı kutu."""
    if "/BBox" not in form:
        return None

    left, bottom, right, top = (float(value) for value in form["/BBox"])
    corners = [(left, bottom), (right, bottom), (right, top), (left, top)]
    own = matrix(form.get("/Matrix", IDENTITY_OPERANDS))
    box = bounds(transform_points(own, corners))

    if box.area <= 0:
        return None

    fitted = (
        translation(-box.left, -box.bottom)
        @ scaling(rect.width / box.width, rect.height / box.height)
        @ translation(rect.left, rect.bottom)
    )
    placement = own @ fitted @ user

    return placement, bounds(transform_points(placement, corners))


def _moved_points(user: np.ndarray, values) -> list[float]:
    numbers = [float(value) for value in values]

    return _rounded(transform_points(user, numbers).ravel())


def _rounded(values) -> list[float]:
    return [round(float(value), 4) for value in values]
