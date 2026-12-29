"""Belge modelinin Word'e aktarılabildiğini gösteren en küçük DOCX. Yalnızca
paragraf, başlık boyu ve tek çizgili tablo; ürün özelliği değildir."""

import zipfile
from collections.abc import Sequence
from pathlib import Path
from xml.sax.saxutils import escape

from .layout import TableCandidate, TextBlock

_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006"
_HEADER = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_TYPES = (
    f'<Types xmlns="{_PACKAGE}/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-'
    'package.relationships+xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.'
    "openxmlformats-officedocument.wordprocessingml.document.main+xml"
    '"/></Types>'
)
_RELATIONS = (
    f'<Relationships xmlns="{_PACKAGE}/relationships">'
    f'<Relationship Id="rId1" Type="{_OFFICE}/relationships/officeDocument" '
    'Target="word/document.xml"/></Relationships>'
)
_PAGE_BREAK = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
_BORDERS = "".join(
    f'<w:{side} w:val="single" w:sz="4"/>'
    for side in ("top", "left", "bottom", "right", "insideH", "insideV")
)

Item = TextBlock | TableCandidate


def export_docx(path: Path, pages: Sequence[Sequence[Item]]) -> None:
    body = _PAGE_BREAK.join(
        "".join(
            _table(item)
            if isinstance(item, TableCandidate)
            else _paragraph(item)
            for item in page
        )
        for page in pages
    )
    document = (
        f'<w:document xmlns:w="{_WORD}"><w:body>{body}</w:body></w:document>'
    )

    with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _HEADER + _TYPES)
        archive.writestr("_rels/.rels", _HEADER + _RELATIONS)
        archive.writestr("word/document.xml", _HEADER + document)


def _paragraph(block: TextBlock) -> str:
    text = " ".join(line.text.strip() for line in block.lines)
    # Word yazı boyutunu yarım punto olarak tutar.
    size = round(block.lines[0].size * 2)

    return (
        f'<w:p><w:r><w:rPr><w:sz w:val="{size}"/></w:rPr>'
        f'<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'
    )


def _table(table: TableCandidate) -> str:
    grid = "<w:gridCol/>" * (len(table.columns) - 1)
    rows = "".join(
        "<w:tr>"
        + "".join(
            f"<w:tc><w:p><w:r><w:t>{escape(cell)}</w:t></w:r></w:p></w:tc>"
            for cell in row
        )
        + "</w:tr>"
        for row in table.cells
    )

    # Tablodan sonra paragraf zorunludur.
    return (
        f"<w:tbl><w:tblPr><w:tblBorders>{_BORDERS}</w:tblBorders></w:tblPr>"
        f"<w:tblGrid>{grid}</w:tblGrid>{rows}</w:tbl><w:p/>"
    )
