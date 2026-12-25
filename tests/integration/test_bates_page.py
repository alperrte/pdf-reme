"""Bates ekranı. Önizleme sahtedir, numaralandırma gerçektir; senaryo gerçek
ayarlara ve kütüphaneye dokunmayan ayrı bir süreçte çalışır."""

import os
import subprocess
import sys
from pathlib import Path

from test_compression_gateway import PREAMBLE

SCENARIO = r"""
from contextlib import contextmanager

from sqlalchemy.exc import OperationalError

from pdf_reme.application.bates.options import (
    BatesOptions,
    BatesPosition,
    PageScope,
)
from pdf_reme.application.bates.preview import BatesPreviewResult
from pdf_reme.application.enhancement.result import PreviewImage
from pdf_reme.presentation.pages.bates_page import BatesPage
from pdf_reme.presentation.widgets.app_dialog import AppDialog

sessions = []
requests = []


class FakePreview:
    def __init__(self, path):
        self.path = path
        with pikepdf.open(path) as document:
            self.page_count = len(document.pages)
        self.closed = False
        sessions.append(self)

    def render(self, page, request, cancellation):
        number = request.number
        requests.append(
            (
                Path(self.path).stem,
                page,
                None if number is None else request.format.text(number),
            )
        )
        return BatesPreviewResult(PreviewImage(40, 60, bytes(40 * 60 * 3)))

    def close(self):
        self.closed = True


gw.BatesPreview = FakePreview

informed = []
chosen = []
AppDialog.inform = staticmethod(lambda *a, **k: informed.append(k))
AppDialog.choose = staticmethod(lambda *a, **k: chosen.append(k))


def wait_for(condition, timeout=60):
    end = time.time() + timeout
    while not condition() and time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    QCoreApplication.processEvents()
    assert condition(), "zaman asimi"


def pdf(name, pages):
    path = files / f"{name}.pdf"
    with pikepdf.new() as document:
        for _ in range(pages):
            document.add_blank_page(page_size=(595, 842))
        document.save(path)
    return str(path)


def footer_pdf(name, footers):
    # Her sayfanın sağ altında, istenirse bir altbilgi.
    path = files / f"{name}.pdf"
    with pikepdf.new() as document:
        for has_footer in footers:
            added = document.add_blank_page(page_size=(595, 842))
            if has_footer:
                added.Contents = document.make_stream(
                    b"0 g 480 20 100 25 re f"
                )
        document.save(path)
    return str(path)


def ranges():
    return [
        (Path(path).stem, item.first, item.last)
        for path, item in page._numbers.items()
    ]


def settle():
    wait_for(lambda: page._session.is_idle)


def run():
    page._run_button.click()
    wait_for(lambda: not page._runner.is_running)


def shown_details():
    return dict(chosen[-1]["details"])


def label(key):
    return translation(f"bates.result.{key}")


language.set_language("tr")
page = BatesPage()
page.resize(1000, 800)
page.show()
settings = page._settings
run_enabled = page._run_button.isEnabled

# --- belgeler arası devam; önizleme listeyle aynı numarayı ister ---
page._add_paths([pdf("A", 10), pdf("B", 15), pdf("C", 5)])
settings.prefix_input.setText("ZETA-")
settle()
assert run_enabled()
assert ranges() == [("A", 1, 10), ("B", 11, 25), ("C", 26, 30)]
assert settings.example_label.text() == "ZETA-000001"
assert requests[-1] == ("A", 1, "ZETA-000001")

page._select_document(1)
page._show_page(3)
settle()
assert requests[-1] == ("B", 3, "ZETA-000013")

# --- sıra değişince aralıklar ve önizleme yenilenir ---
page._move_file(2, -1)
settle()
assert ranges() == [("A", 1, 10), ("C", 11, 15), ("B", 16, 30)]
assert requests[-1] == ("B", 3, "ZETA-000018")

# --- belge çıkarma ve her belgede baştan başlama ---
page._remove_file(0)
settle()
assert ranges() == [("C", 1, 5), ("B", 6, 20)]
assert requests[-1] == ("B", 3, "ZETA-000008")
settings.restart_check.setChecked(True)
assert ranges() == [("C", 1, 5), ("B", 1, 15)]
settings.restart_check.setChecked(False)

# --- sayfa seçimi: seçilmeyen sayfa numara tüketmez ---
settings.scope_grid.buttons["custom"].click()
assert not run_enabled()
settings.pages_input.setText("2-3, 99")
assert settings.pages_error.isVisibleTo(settings) and not run_enabled()
settings.pages_input.setText("3, 6")
settle()
assert ranges() == [("C", 1, 1), ("B", 2, 3)] and run_enabled()
assert requests[-1] == ("B", 3, "ZETA-000002")
settings.count_skipped_check.setChecked(True)
assert ranges() == [("C", 3, 3), ("B", 8, 11)]
settings.scope_grid.buttons["odd"].click()
options = settings.options()
assert options.scope is PageScope.ODD and options.pages is None

# --- anlaşılır uyarılar; yanlış ayarla başlatılamaz ---
settings.prefix_input.setText("😀-")
assert "😀" in settings.format_error.text() and not run_enabled()
settings.prefix_input.setText("A-")
settings.start_input.setText("")
assert settings.format_error.text() == translation("bates.invalid.start")
assert not run_enabled()
settings.start_input.setText("7")
settings.step_input.setText("0")
assert settings.options() is None and not run_enabled()
settings.step_input.setText("2")
assert run_enabled()

# --- sıfırlama ---
settings.position_grid.buttons["top_left"].click()
assert settings.options().style.position is BatesPosition.TOP_LEFT
page._reset_button.click()
assert settings.options() == BatesOptions()

# --- dil değişince metinler ve ad yenilenir ---
language.set_language("en")
page.retranslate_ui()
assert page._run_button.text() == translation("bates.action", "en")
language.set_language("tr")
page.retranslate_ui()

# --- gerçek numaralandırma: dosyalar ve kütüphane kayıtları ---
originals = {path: Path(path).read_bytes() for path in page._paths}
settings.prefix_input.setText("ZETA-")
run()
assert not informed, informed
assert shown_details()[label("pages")] == "20"
assert shown_details()[label("first")] == "ZETA-000001"
assert shown_details()[label("last")] == "ZETA-000020"
with gw._scope() as database:
    records = [
        (item.display_name, item.generation_type, item.page_count)
        for item in database.query(Document).order_by(Document.display_name)
    ]
assert records == [
    ("B_numarali.pdf", "pdf_bates", 15),
    ("C_numarali.pdf", "pdf_bates", 5),
]
assert all(Path(p).read_bytes() == data_ for p, data_ in originals.items())
assert not page._paths and all(item.closed for item in sessions)

# --- kısmi hata: hangi dosyanın neden başarısız olduğu görünür ---
page._add_paths([pdf("D", 2), pdf("bozuk", 2), pdf("E", 1)])
settle()
(files / "bozuk.pdf").write_bytes(b"%PDF-1.7 bozuk")
settings.scope_grid.buttons["even"].click()
run()
assert chosen[-1]["title"] == translation("bates.partial_title")
reasons = {item.name: item.detail for item in chosen[-1]["items"]}
assert reasons["bozuk.pdf"] == translation("op.error.corrupt_pdf")
assert reasons["E.pdf"] == translation("bates.range.none")

# --- tek belge: adı kullanıcı belirler, boş ad engellenir ---
page._add_paths([pdf("tek", 1)])
settle()
assert settings.name_input.text() == "tek_numarali"
page._reset_button.click()
settings.name_input.setText(" ")
assert not run_enabled()
settings.name_input.setText("dava")
run()
assert shown_details()[label("first")] == "000001"
with gw._scope() as database:
    assert database.query(Document).filter_by(display_name="dava.pdf").count()

# --- eklendikten sonra değişen belge: önce ekran yenilenir ---
page._reset_button.click()
page._add_paths([pdf("F", 2), pdf("G", 3), pdf("H", 1)])
settle()
pdf("G", 5)
page._list.row_clicked.emit(1)
settle()
assert ranges() == [("F", 1, 2), ("G", 3, 7), ("H", 8, 8)]
pdf("H", 4)
reported = len(chosen)
page._run_button.click()
assert not page._runner.is_running and len(chosen) == reported
assert informed.pop()["title"] == translation("bates.changed_title")
assert ranges() == [("F", 1, 2), ("G", 3, 7), ("H", 8, 11)]
settle()
run()
assert shown_details()[label("last")] == "000011"

# --- kütüphane kaydı yapılamazsa neden doğru söylenir, dosya kalmaz ---
kept = sorted(gw.AppPaths().generated_dir.iterdir())
real_scope = gw._scope


@contextmanager
def failing_scope():
    with real_scope() as database:
        yield database
        raise OperationalError("COMMIT", None, Exception("disk"))


gw._scope = failing_scope
page._add_paths([pdf("kayit", 1)])
settle()
run()
gw._scope = real_scope
assert informed.pop()["body"] == translation("op.error.library_failed")
assert sorted(gw.AppPaths().generated_dir.iterdir()) == kept
page.clear_files()

# --- çakışma: uyarı ve öneri; konum kullanıcı istemeden değişmez ---
def checked():
    wait_for(lambda: not page._overlap.is_checking and page._overlap.report)


def is_shown(widget):
    return widget.isVisibleTo(settings)


page._reset_button.click()
page._add_paths([footer_pdf("alt", [False, True, True])])
checked()
assert is_shown(settings.overlap_warning) and "2" in (
    settings.overlap_warning.text()
)
assert settings.options().style.position is BatesPosition.BOTTOM_RIGHT
settings.avoid_check.setChecked(True)
assert not is_shown(settings.overlap_warning)
checked()
assert is_shown(settings.overlap_hint) and "2" in settings.overlap_hint.text()
settings.avoid_check.setChecked(False)
checked()
assert is_shown(settings.suggestion_button)
settings.suggestion_button.click()
assert settings.options().style.position is BatesPosition.BOTTOM_CENTER
checked()
assert not is_shown(settings.overlap_warning)
assert not is_shown(settings.suggestion_button)
language.set_language("en")
page.retranslate_ui()
checked()
assert settings.overlap_hint.text() == translation("bates.overlap.none", "en")
language.set_language("tr")
page.retranslate_ui()

# Numaralandırma sürerken sayfalar ikinci kez okunmaz.
settings.position_grid.buttons["bottom_right"].click()
settings.avoid_check.setChecked(True)
page._run_button.click()
assert not page._overlap.is_checking
wait_for(lambda: not page._runner.is_running)
assert shown_details()[label("moved")] == "2"
page.clear_files()
page._reset_button.click()

# --- iptal: ileti yok, belgeler listede kalır ---
started = threading.Event()


def cancelled_run(sources, options, report, cancellation):
    started.set()
    while not cancellation.is_cancelled:
        time.sleep(0.005)
    cancellation.raise_if_cancelled()


gw.number_pdfs = cancelled_run
reported = len(chosen)
page._add_paths([pdf("iptal", 2)])
page._run_button.click()
wait_for(started.is_set)
# İş sürerken liste ve ayarlar klavyeyle de değiştirilemez.
assert not page._clear_button.isEnabled()
page._clear_button.clicked.emit()
page._move_file(0, 0)
assert len(page._paths) == 1 and not settings.prefix_input.isEnabled()
page._runner.cancel()
wait_for(lambda: not page._runner.is_running)
assert len(chosen) == reported and not informed and run_enabled()
assert len(page._paths) == 1
page.shutdown()
assert all(item.closed for item in sessions)
"""


def test_bates_page(tmp_path):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    env["PDFREME_TEST_DATA"] = str(tmp_path / "pdfreme_test_data")
    env["PDF_REME_DATABASE_URL"] = (
        f"sqlite:///{(tmp_path / 'pdfreme_test.db').as_posix()}"
    )
    env["PYTHONIOENCODING"] = "utf-8"
    env["QT_QPA_PLATFORM"] = "offscreen"

    result = subprocess.run(
        [sys.executable, "-c", PREAMBLE + SCENARIO + "\nprint('SCENARIO OK')"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SCENARIO OK" in result.stdout
    # Qt yuvalarında yükselen hatalar süreci düşürmez; burada yakalanır.
    assert "Traceback" not in result.stderr, result.stderr
