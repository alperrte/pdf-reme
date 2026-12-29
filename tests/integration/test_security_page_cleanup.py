"""Şifreleme sonrası temizlik seçenekleri (Item 5): kütüphane kopyasını çöpe
taşıma ve kaynak dosyayı diskten kaldırma.

`test_ui_fix_pack_1.py` ile aynı desen: sunum katmanı gateway'i içe
aktarılırken gerçek uygulama veri klasörünü/veritabanını oluşturduğundan
senaryo, veri klasörü geçici dizine yönlendirilmiş ayrı bir süreçte
(offscreen Qt) çalışır.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

PREAMBLE = r"""
import os
import sys
import time
from pathlib import Path

import pdf_reme.shared.paths.app_paths as app_paths

data = Path(os.environ["PDFREME_TEST_DATA"])
app_paths.get_app_data_dir = lambda: data

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)

import pikepdf
from pypdf import PdfWriter
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from pdf_reme.infrastructure.database.base import Base
from pdf_reme.infrastructure.database.connection import engine
from pdf_reme.infrastructure.database.models.document import Document

assert "pdfreme_test" in str(engine.url)
Base.metadata.create_all(bind=engine)

from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.widgets.app_dialog import AppDialog
from pdf_reme.presentation.pages.security_page import SecurityPage

files = data / "files"
files.mkdir(parents=True)

# İşlem sonucu diyaloğu (`AppDialog.choose`) gerçek bir modal `exec()`
# çalıştırır; offscreen ortamında hiçbir etkileşim onu kapatmayacağından
# testi sonsuza dek bloklar -- `test_ui_fix_pack_1.py` ile aynı desen.
AppDialog.choose = staticmethod(lambda *a, **k: None)


def pump(ms=300):
    end = time.time() + ms / 1000
    while time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)


def wait_idle(page, timeout=60):
    end = time.time() + timeout
    while page._runner.is_running and time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    pump(150)
    assert not page._runner.is_running, "işlem zaman aşımına uğradı"


def make_pdf(name):
    path = files / name
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=280)
    with path.open("wb") as handle:
        writer.write(handle)
    return str(path)


asked = []
informed = []
answer = True


def ask(*args, **kwargs):
    asked.append(kwargs["title"])
    return answer


AppDialog.ask = staticmethod(ask)
AppDialog.inform = staticmethod(
    lambda *a, **kwargs: informed.append(kwargs["body"])
)
tr = None


def add_to_library(name):
    assert backend_gateway.import_documents([make_pdf(name)])[0].status == (
        "imported"
    )
    return backend_gateway.fetch_library_documents()[0]


def encrypt(path, trash=False, remove=False):
    # Kutuların açılıştaki durumunu doğrular, sonra seçimi yapıp şifreler.
    global tr

    page = SecurityPage()
    tr = page._language_manager.tr
    page.resize(900, 700)
    page.show()
    page._add_paths([path])
    pump(200)

    assert not page._enc_trash_library_check.isChecked()
    assert not page._enc_remove_source_check.isChecked()

    for check, wanted in (
        (page._enc_trash_library_check, trash),
        (page._enc_remove_source_check, remove),
    ):
        if wanted:
            check.click()

    page._enc_password.setText("gizli-123")
    page._enc_confirm.setText("gizli-123")
    page._enc_name.setText("kilitli")
    pump(100)
    assert page._enc_button.isEnabled()
    page._enc_button.click()
    wait_idle(page)


def library_ids():
    return {doc.id for doc in backend_gateway.fetch_library_documents()}


def trash_ids():
    return {doc.id for doc in backend_gateway.fetch_trashed()}


def database_ids():
    with Session(engine) as session:
        return set(session.scalars(select(Document.id)))


def after_encryption(action):
    # Şifreleme biter bitmez, temizlik başlamadan verilen işi yapar.
    encrypt_pdf = backend_gateway.encrypt_pdf

    def encrypt_then_act(*args, **kwargs):
        result = encrypt_pdf(*args, **kwargs)
        action(result)
        return result

    backend_gateway.encrypt_pdf = encrypt_then_act


def replace_source_after_encryption(path):
    after_encryption(lambda _result: Path(path).write_bytes(b"baska dosya"))
"""

# Varsayılan: kullanıcı istemedikçe hiçbir dosyaya dokunulmaz.
SCENARIO_DEFAULTS = r"""
original = add_to_library("belge.pdf")
encrypt(original.stored_path)

assert original.id in library_ids() and len(library_ids()) == 2
assert not trash_ids()
assert Path(original.stored_path).exists()
assert not asked and not informed
"""

# Kaynak, çöpe taşınan kütüphane kopyasının kendisidir: ayrıca silinmez.
SCENARIO_BOTH = r"""
original = add_to_library("belge.pdf")
encrypt(original.stored_path, trash=True, remove=True)

assert trash_ids() == {original.id}
assert len(library_ids()) == 1 and original.id not in library_ids()
assert not Path(original.stored_path).exists()
assert not asked and not informed
"""

# Kütüphanedeki kaynak kaldırılınca kaydı da kalkar; dosyasız kayıt kalmaz.
SCENARIO_REMOVE_LIBRARY_SOURCE = r"""
original = add_to_library("belge.pdf")
encrypt(original.stored_path, remove=True)

assert len(asked) == 1 and not informed
assert not Path(original.stored_path).exists()
assert database_ids() == library_ids() and len(library_ids()) == 1
assert not trash_ids()
"""

SCENARIO_REMOVE_OUTSIDE_SOURCE = r"""
original = add_to_library("kutuphane.pdf")
source = make_pdf("disarida.pdf")
encrypt(source, trash=True, remove=True)

assert len(asked) == 1 and not informed
assert not Path(source).exists()
assert original.id in library_ids() and Path(original.stored_path).exists()
assert not trash_ids()
"""

SCENARIO_DECLINED = r"""
answer = False
original = add_to_library("belge.pdf")
encrypt(original.stored_path, remove=True)

assert len(asked) == 1 and not informed
assert Path(original.stored_path).exists()
assert original.id in library_ids() and not trash_ids()
"""

SCENARIO_SOURCE_REPLACED = r"""
source = make_pdf("disarida.pdf")
replace_source_after_encryption(source)
encrypt(source, remove=True)

assert informed == [tr("op.error.cleanup_source_changed")]
assert Path(source).read_bytes() == b"baska dosya"
"""

SCENARIO_LIBRARY_COPY_REPLACED = r"""
original = add_to_library("belge.pdf")
replace_source_after_encryption(original.stored_path)
encrypt(original.stored_path, trash=True, remove=True)

assert informed == [tr("op.error.cleanup_source_changed")] and not asked
assert Path(original.stored_path).read_bytes() == b"baska dosya"
assert original.id in library_ids() and not trash_ids()
"""

SCENARIO_COPY_LOST = r"""
source = make_pdf("disarida.pdf")
after_encryption(
    lambda result: Path(result.document.stored_path).write_bytes(b"hasarli")
)
encrypt(source, remove=True)

assert informed == [tr("op.error.cleanup_copy_changed")]
assert Path(source).exists()
"""

SCENARIO_SOURCE_MOVED = r"""
source = Path(make_pdf("disarida.pdf"))
moved = source.with_name("tasindi.pdf")
after_encryption(lambda _result: source.rename(moved))
encrypt(str(source), remove=True)

assert informed == [tr("op.error.cleanup_source_changed")]
assert moved.exists()
"""

SCENARIO_LIBRARY_UNREADABLE = r"""
source = make_pdf("disarida.pdf")


def fail():
    raise OperationalError("select", {}, Exception("kilitli"))


after_encryption(
    lambda _result: setattr(backend_gateway, "fetch_library_documents", fail)
)
encrypt(source, remove=True)

assert informed == [tr("op.error.library_failed")]
assert Path(source).exists()
"""

# Dosya silinemezse belge çöpte kalır; geri yüklenebilir.
SCENARIO_DELETE_FAILS = r"""
original = add_to_library("belge.pdf")


def fail(*args):
    raise PermissionError("kilitli")


backend_gateway.TrashFileManager.permanently_delete = fail
encrypt(original.stored_path, remove=True)

assert informed == [tr("op.error.permission_denied")]
assert trash_ids() == {original.id}
backend_gateway.restore_from_trash(original.id)
assert Path(original.stored_path).exists()
"""

# Dosyası silinen belgenin kaydı silinemezse kayıt kütüphaneye dönmez.
SCENARIO_RECORD_NOT_DELETED = r"""
original = add_to_library("belge.pdf")
delete = Session.delete


def fail(*args):
    raise OperationalError("delete", {}, Exception("kilitli"))


Session.delete = fail
encrypt(original.stored_path, remove=True)

assert informed == [tr("op.error.library_failed")]
assert trash_ids() == {original.id} and original.id not in library_ids()
Session.delete = delete
backend_gateway.permanently_delete(original.id)
assert original.id not in database_ids()
"""

# Aynı dosyanın başka yazılmış yolu kütüphanedeki belgeyi gösterir; aynı
# içeriğe bağlı ayrı bir dosya adı ise göstermez.
SCENARIO_OTHER_NAMES = r"""
original = add_to_library("belge.pdf")
find = backend_gateway.find_active_document_by_path
stored = Path(original.stored_path)

if os.name == "nt":
    alias = "\\\\?\\" + str(stored)
    assert Path(alias).resolve() != stored.resolve()
    assert find(alias).id == original.id

linked = files / "bagli.pdf"
os.link(stored, linked)
assert find(str(linked)) is None
encrypt(str(linked), remove=True)

assert not informed and not linked.exists()
assert original.id in library_ids() and stored.exists()
"""

# Kopya içerik kaybettiyse yayınlanmaz ve temizlik hiç başlamaz.
SCENARIO_INCOMPLETE_COPY = r"""
original = add_to_library("belge.pdf")
save = pikepdf.Pdf.save


def lose_page_size(pdf, target, **options):
    save(pdf, target, **options)

    with pikepdf.open(
        target, password="gizli-123", allow_overwriting_input=True
    ) as copy:
        copy.pages[0].mediabox = (0, 0, 10, 10)
        save(copy, target, **options)


pikepdf.Pdf.save = lose_page_size
encrypt(original.stored_path, trash=True, remove=True)

assert not asked
assert database_ids() == {original.id} == library_ids()
assert Path(original.stored_path).exists() and not trash_ids()
generated = data / "library" / "generated"
assert not list(generated.iterdir())
"""


def _run(scenario: str, tmp_path: Path) -> None:
    src_dir = Path(__file__).resolve().parents[2] / "src"

    env = os.environ.copy()
    env["PYTHONPATH"] = str(src_dir)
    env["PDFREME_TEST_DATA"] = str(tmp_path / "pdfreme_test_data")
    env["PDF_REME_DATABASE_URL"] = (
        f"sqlite:///{(tmp_path / 'pdfreme_test.db').as_posix()}"
    )
    env["PYTHONIOENCODING"] = "utf-8"
    env["QT_QPA_PLATFORM"] = "offscreen"

    result = subprocess.run(
        [sys.executable, "-c", PREAMBLE + scenario + "\nprint('SCENARIO OK')"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SCENARIO OK" in result.stdout


@pytest.mark.parametrize(
    "scenario",
    [
        SCENARIO_DEFAULTS,
        SCENARIO_BOTH,
        SCENARIO_REMOVE_LIBRARY_SOURCE,
        SCENARIO_REMOVE_OUTSIDE_SOURCE,
        SCENARIO_DECLINED,
        SCENARIO_SOURCE_REPLACED,
        SCENARIO_LIBRARY_COPY_REPLACED,
        SCENARIO_COPY_LOST,
        SCENARIO_SOURCE_MOVED,
        SCENARIO_LIBRARY_UNREADABLE,
        SCENARIO_DELETE_FAILS,
        SCENARIO_RECORD_NOT_DELETED,
        SCENARIO_OTHER_NAMES,
        SCENARIO_INCOMPLETE_COPY,
    ],
    ids=[
        "defaults_keep_everything",
        "both_choices",
        "remove_library_source",
        "remove_outside_source",
        "declined_confirmation",
        "source_replaced",
        "library_copy_replaced",
        "encrypted_copy_damaged",
        "source_moved",
        "library_unreadable",
        "delete_fails",
        "record_not_deleted",
        "other_names_of_the_file",
        "incomplete_copy",
    ],
)
def test_cleanup_after_encryption(tmp_path, scenario):
    _run(scenario, tmp_path)
