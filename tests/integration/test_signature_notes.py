"""Araç ekranlarında gömülü ve ayrık imza uyarısı (sentetik veri)."""

import pytest
from test_merge_page_selection import _run

SETUP = r"""
import pikepdf

from pdf_reme.presentation.i18n import get_language_manager
from pdf_reme.presentation.pages.edit_page import EditPage
from pdf_reme.presentation.pages.split_page import SplitPage

language = get_language_manager()


def sign(path):
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        signature = pikepdf.Dictionary(
            Type=pikepdf.Name.Sig,
            ByteRange=[0, 10, 20, 10],
            Contents=pikepdf.String(bytes(16)),
        )
        field = pikepdf.Dictionary(
            FT=pikepdf.Name.Sig, T=pikepdf.String("imza"), V=signature
        )
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=[field])
        pdf.save(path)
    return path


def note(page):
    label = page._signature_note
    assert label.isHidden() == (not label.text()), label.text()
    return label.text()


plain = make_pdf("duz.pdf")
signed = sign(make_pdf("imzali.pdf"))
beside = make_pdf("ayrik.pdf")
Path(beside + ".p7s").write_bytes(b"imza")

embedded_text = language.tr("tool.signature.embedded")
detached_text = language.tr("tool.signature.detached").format(
    name="ayrik.pdf.p7s"
)
"""

TOOLS = r"""
page = MergePage()
page._add_paths([plain])
assert note(page) == ""
page._add_paths([signed])
assert note(page) == embedded_text
page._add_paths([beside])
assert note(page) == embedded_text + "\n" + detached_text

other = "en" if language.current_language == "tr" else "tr"
language.set_language(other)
page.retranslate_ui()
assert note(page) == (
    language.tr("tool.signature.embedded")
    + "\n"
    + language.tr("tool.signature.detached").format(name="ayrik.pdf.p7s")
)
page._remove_file(1)
page._remove_file(1)
assert note(page) == ""

page = SplitPage()
page._add_paths([signed])
assert note(page) == language.tr("tool.signature.embedded")
page.clear_files()
assert note(page) == ""

print("SCENARIO OK")
"""

REJECTING_TOOLS = r"""
from pdf_reme.presentation.pages.bates_page import BatesPage
from pdf_reme.presentation.pages.compress_page import CompressPage
from pdf_reme.presentation.pages.enhance_page import EnhancePage

# Gömülü imzada ekranın kendi ret iletisi vardır; ikincisi gösterilmez.
for page_type in (BatesPage, CompressPage, EnhancePage):
    page = page_type()
    page._add_paths([signed])
    assert note(page) == ""
    page.clear_files()
    page._add_paths([beside])
    assert note(page) == detached_text
    page.clear_files()
    page.shutdown()

print("SCENARIO OK")
"""

EDITOR = r"""
page = EditPage()
page._open_source(plain)
assert page._notice == ""
page._open_source(signed)
assert embedded_text in page._status_text()
page._open_source(beside)
assert detached_text in page._status_text()
page.shutdown()

print("SCENARIO OK")
"""

ENCRYPTED = r"""
from pypdf import PdfReader

from pdf_reme.presentation.widgets.encrypted_pdf_password_dialog import (
    EncryptedPdfPasswordDialog,
)

locked = str(files / "kilitli.pdf")
writer = PdfWriter(clone_from=PdfReader(plain))
writer.encrypt("parola", algorithm="AES-256")
writer.write(locked)
Path(locked + ".p7s").write_bytes(b"imza")
EncryptedPdfPasswordDialog.prompt = staticmethod(lambda *a, **k: "parola")

page = MergePage()
page._add_paths([locked])
assert page._paths != [locked]
assert note(page) == language.tr("tool.signature.detached").format(
    name="kilitli.pdf.p7s"
)
page.clear_files()

print("SCENARIO OK")
"""


@pytest.mark.parametrize(
    "scenario",
    [TOOLS, REJECTING_TOOLS, EDITOR, ENCRYPTED],
    ids=["tools", "rejecting-tools", "editor", "encrypted"],
)
def test_signature_note(tmp_path, scenario):
    _run(SETUP + scenario, tmp_path)
