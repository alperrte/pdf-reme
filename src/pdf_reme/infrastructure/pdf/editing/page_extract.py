"""Tek sayfayı, olduğu gibi, ayrı bir PDF'e yazar; düzenleme bu küçük
belgede denetlenir ve kayıtta çıktıyla karşılaştırılır."""

from pathlib import Path

import pikepdf
from pikepdf import Array, Dictionary, Name, Object, StreamDecodeLevel

_INHERITABLE_KEYS = ("/Resources", "/MediaBox", "/CropBox", "/Rotate")
# Widget'ın çizimini etkileyen form ayarları. Alan ağacı alınmaz: görünüm
# akışları annotation'dadır, ağaç ise öbür sayfaların alanlarını da getirir.
_FORM_KEYS = ("/NeedAppearances", "/DA", "/DR", "/Q")


def extract_page(pdf: pikepdf.Pdf, index: int, target: Path) -> None:
    """`pdf` değişmez. Öbür sayfalara giden bağlantılar boşa düşer."""
    extract_page_object(pdf, pdf.pages[index].obj, target)


def extract_page_object(pdf: pikepdf.Pdf, page: Object, target: Path) -> None:
    """`extract_page` gibi; sayfa ağacında olmayan sayfa da verilebilir."""
    with pikepdf.new() as output:
        # qpdf sayfa kopyalarken /Parent'a ve başka sayfalara geçmez.
        copy = output.copy_foreign(page)

        for key in _INHERITABLE_KEYS:
            if key not in copy:
                value = _inherited(page, key)

                if value is not None:
                    copy[key] = imported(output, value)

        output.pages.append(pikepdf.Page(copy))
        _copy_layers(pdf, output)
        _copy_form_settings(pdf, output, copy)
        # Akışlar yeniden kodlanmaz; kayıttaki karşılaştırma hızlı kalır.
        output.save(
            target,
            static_id=True,
            compress_streams=False,
            stream_decode_level=StreamDecodeLevel.none,
            fix_metadata_version=False,
            min_version=pdf.pdf_version,
        )


def _inherited(page: Object, key: str) -> Object | None:
    seen = set()
    node = page.get("/Parent")

    while isinstance(node, Dictionary) and node.objgen not in seen:
        if key in node:
            return node[key]

        seen.add(node.objgen)
        node = node.get("/Parent")

    return None


def imported(output: pikepdf.Pdf, value: object) -> object:
    """Başka belgedeki değerin `output` içindeki karşılığı. Özyineleme yalnızca
    doğrudan nesnelerdedir; derinliklerini qpdf sınırlar."""
    if not isinstance(value, Object):
        return value

    if value.is_indirect:
        return output.copy_foreign(value)

    if isinstance(value, Dictionary):
        return Dictionary(
            {key: imported(output, item) for key, item in value.items()}
        )

    if isinstance(value, Array):
        return Array([imported(output, item) for item in value])

    return value


def _copy_layers(pdf: pikepdf.Pdf, output: pikepdf.Pdf) -> None:
    """Kopyalanan katmanlar sayfa kaynaklarındakiyle aynı nesne kalır."""
    layers = pdf.Root.get("/OCProperties")

    if layers is not None:
        output.Root.OCProperties = imported(output, layers)


def _copy_form_settings(
    pdf: pikepdf.Pdf, output: pikepdf.Pdf, page: Object
) -> None:
    form = pdf.Root.get("/AcroForm")

    if not isinstance(form, Dictionary) or not _has_widget(page):
        return

    settings = Dictionary(Fields=Array())

    for key in _FORM_KEYS:
        if key in form:
            settings[key] = imported(output, form[key])

    output.Root.AcroForm = settings


def _has_widget(page: Object) -> bool:
    annotations = page.get("/Annots")

    return isinstance(annotations, Array) and any(
        isinstance(item, Dictionary) and item.get("/Subtype") == Name.Widget
        for item in annotations
    )
