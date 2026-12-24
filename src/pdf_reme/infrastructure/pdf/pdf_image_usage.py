"""Görsellerin sayfalarda en çok kaç punto genişlikte ve yükseklikte
çizildiğini ölçer."""

import logging
import math
from collections.abc import Iterator
from dataclasses import dataclass, field

import pikepdf
from pikepdf import Name, Stream

logger = logging.getLogger(__name__)

ObjectId = tuple[int, int]
Matrix = tuple[float, float, float, float, float, float]
# Kaynak sözlüğünün sahibi ve sözlüğün kendisi.
_Resources = tuple[ObjectId, pikepdf.Object]
# Görsel kimliği → en büyük (genişlik, yükseklik).
_Sizes = dict[ObjectId, tuple[float, float]]

_TEXT_OPERATORS = frozenset({"Tj", "TJ", "'", '"'})
_VECTOR_OPERATORS = frozenset(
    {"S", "s", "f", "F", "f*", "B", "B*", "b", "b*", "sh"}
)
_OPERATORS = " ".join(
    sorted({"q", "Q", "cm", "Do", *_TEXT_OPERATORS, *_VECTOR_OPERATORS})
)
_IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_TILING_PATTERN = 1
_MAX_FORM_DEPTH = 20
# Kimliği olmayan sözlükler üzerinden dönen döngüyü keser.
_MAX_ANONYMOUS_OWNERS = 1000
# PDF adları UTF-8 olmayabilir; UnicodeDecodeError bir ValueError'dur.
PDF_OBJECT_ERRORS = (
    pikepdf.PdfError,
    AttributeError,
    TypeError,
    ValueError,
)


@dataclass
class _Content:
    """Bir sayfanın veya formun kendi koordinatlarındaki ölçümü."""

    sizes: _Sizes = field(default_factory=dict)
    has_text: bool = False
    has_vector: bool = False

    def add(self, image_id: ObjectId, width: float, height: float) -> None:
        known = self.sizes.get(image_id, (0.0, 0.0))
        self.sizes[image_id] = (max(known[0], width), max(known[1], height))


class PdfImageUsage:
    """Sayfalar `add_page` ile tek tek eklenir. Bir görsel desen, Type3
    font, saydamlık grubu veya annotation görünümünden de çizilebiliyorsa
    gerçek boyutu bilinemez ve ölçülmemiş sayılır."""

    def __init__(self, pdf: pikepdf.Pdf) -> None:
        self._pdf = pdf
        self._sizes: _Sizes = {}
        # None: form şu an ölçülüyor.
        self._forms: dict[ObjectId, _Content | None] = {}
        self._unmeasured: set[ObjectId] = set()
        # Görselleri ölçülemeyen kaynak sözlükleri.
        self._hidden: list[_Resources] = []
        self._hidden_seen: set[ObjectId] = set()
        self._anonymous_owners = 0
        self._complete = True

    def add_page(self, page: pikepdf.Page) -> tuple[bool, bool]:
        """(metin var mı, vektör çizim var mı)."""
        content = _Content()

        try:
            resources = (page.obj.objgen, page.resources)
            scale = float(page.obj.get("/UserUnit", 1))
            content = self._measure(page, resources, 0)

            for image_id, size in content.sizes.items():
                known = self._sizes.get(image_id, (0.0, 0.0))
                self._sizes[image_id] = (
                    max(known[0], size[0] * scale),
                    max(known[1], size[1] * scale),
                )

            for appearance in _appearance_streams(page):
                self._hide(appearance, resources)

            self._mark_hidden()
        except PDF_OBJECT_ERRORS as error:
            # Okunamayan sayfa hangi görselleri kullandığını gizler.
            _log("sayfa", error)
            self._complete = False
            self._hidden.clear()

        return content.has_text, content.has_vector

    def display_size(self, image_id: ObjectId) -> tuple[float, float] | None:
        if not self._complete or image_id in self._unmeasured:
            return None

        return self._sizes.get(image_id)

    def _measure(
        self,
        content,
        resources: _Resources,
        depth: int,
    ) -> _Content:
        for owner in _hidden_owners(resources[1]):
            self._hide(owner, resources)

        measured = _Content()

        try:
            self._run(content, resources, measured, depth)
        except PDF_OBJECT_ERRORS as error:
            _log("içerik akışı", error)
            self._hidden.append(resources)

        return measured

    def _run(
        self,
        content,
        resources: _Resources,
        measured: _Content,
        depth: int,
    ) -> None:
        # qpdf bozuk içeriği hata vermeden kırpar; tek iz, ayrıştırma
        # sırasında oluşan uyarılardır.
        self._pdf.get_warnings()
        instructions = pikepdf.parse_content_stream(content, _OPERATORS)
        damaged = bool(self._pdf.get_warnings())
        xobjects = resources[1].get("/XObject", {})
        ctm = _IDENTITY
        stack: list[Matrix] = []

        for operands, operator in instructions:
            operation = str(operator)

            if operation == "q":
                stack.append(ctm)
            elif operation == "Q":
                ctm = stack.pop() if stack else ctm
            elif operation == "cm":
                ctm = _multiply(ctm, _matrix(operands))
            elif operation in _TEXT_OPERATORS:
                measured.has_text = True
            elif operation in _VECTOR_OPERATORS:
                measured.has_vector = True
            elif operands:
                xobject = xobjects.get(str(operands[0]))

                if isinstance(xobject, Stream):
                    self._draw(xobject, ctm, resources, measured, depth)

        if damaged:
            raise ValueError("İçerik akışı bozuk.")

    def _draw(
        self,
        xobject,
        ctm: Matrix,
        resources: _Resources,
        measured: _Content,
        depth: int,
    ) -> None:
        subtype = xobject.get("/Subtype")

        if subtype == Name.Image:
            measured.add(
                xobject.objgen,
                math.hypot(ctm[0], ctm[1]),
                math.hypot(ctm[2], ctm[3]),
            )
        elif subtype == Name.Form:
            form = self._measure_form(xobject, resources, depth)

            if not form.sizes:
                return

            # Form bir kez ölçülür. Eğik veya orantısız dönüşümde sonuç
            # gerçek boyutun üst sınırıdır.
            matrix = xobject.get("/Matrix")
            scale = _largest_scale(
                ctm if matrix is None else _multiply(ctm, _matrix(matrix))
            )

            for image_id, (width, height) in form.sizes.items():
                measured.add(image_id, width * scale, height * scale)

    def _measure_form(
        self,
        form,
        parent: _Resources,
        depth: int,
    ) -> _Content:
        known = self._forms.get(form.objgen, form)

        if isinstance(known, _Content):
            return known

        resources = form.get("/Resources")

        # Döngüsel, çok derin veya kaynaklarını sayfadan alan form.
        if known is None or depth >= _MAX_FORM_DEPTH or resources is None:
            self._hide(form, parent)
            return _Content()

        self._forms[form.objgen] = None
        measured = self._measure(
            form, (form.objgen, resources), depth + 1
        )
        self._forms[form.objgen] = measured

        return measured

    def _hide(self, owner, parent: _Resources) -> None:
        resources = owner.get("/Resources")

        # Kaynak sözlüğü olmayan nesne, çizildiği yerinkini kullanır.
        self._hidden.append(
            parent if resources is None else (owner.objgen, resources)
        )

    def _mark_hidden(self) -> None:
        while self._hidden:
            owner_id, resources = hidden = self._hidden.pop()

            if owner_id == (0, 0):
                self._anonymous_owners += 1

                if self._anonymous_owners > _MAX_ANONYMOUS_OWNERS:
                    raise ValueError("Kaynak sözlükleri döngüsel.")
            elif owner_id in self._hidden_seen:
                continue

            self._hidden_seen.add(owner_id)

            for xobject in resources.get("/XObject", {}).values():
                subtype = xobject.get("/Subtype")

                if subtype == Name.Image:
                    self._unmeasured.add(xobject.objgen)
                elif subtype == Name.Form:
                    self._hide(xobject, hidden)

            for owner in _hidden_owners(resources):
                self._hide(owner, hidden)


def _hidden_owners(resources) -> Iterator:
    """Form dışında, kendi kaynaklarından görsel çizebilen nesneler."""
    for pattern in resources.get("/Pattern", {}).values():
        if pattern.get("/PatternType") == _TILING_PATTERN:
            yield pattern

    for state in resources.get("/ExtGState", {}).values():
        soft_mask = state.get("/SMask")

        if isinstance(soft_mask, pikepdf.Dictionary) and "/G" in soft_mask:
            yield soft_mask.G

    for font in resources.get("/Font", {}).values():
        if font.get("/Subtype") == Name.Type3:
            yield font


def _appearance_streams(page: pikepdf.Page) -> Iterator:
    for annotation in page.obj.get("/Annots", []):
        for appearance in annotation.get("/AP", {}).values():
            if isinstance(appearance, Stream):
                yield appearance
            else:
                yield from appearance.values()


def _matrix(values) -> Matrix:
    a, b, c, d, e, f = (float(value) for value in values)

    return a, b, c, d, e, f


def _multiply(current: Matrix, matrix: Matrix) -> Matrix:
    a1, b1, c1, d1, e1, f1 = current
    a2, b2, c2, d2, e2, f2 = matrix

    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _largest_scale(matrix: Matrix) -> float:
    """Matrisin bir uzunluğu büyütebileceği en yüksek oran."""
    a, b, c, d = matrix[:4]

    return (math.hypot(a + d, b - c) + math.hypot(a - d, b + c)) / 2


def _log(context: str, error: Exception) -> None:
    # Dosya yolu ve belge içeriği loglanmaz.
    logger.warning(
        "PDF verisi okunamadı (%s): %s",
        context,
        type(error).__name__,
    )
