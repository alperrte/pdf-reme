"""Araçlar var olan dosyayı ezmez, başarısız işten dosya bırakmaz.

Senaryolar geçici veri klasöründe, ayrı süreçte ve sentetik dosyalarla koşar.
"""

import os
import subprocess
import sys
from pathlib import Path

from test_compression_gateway import PREAMBLE

SRC_DIR = Path(__file__).resolve().parents[2] / "src"

TOOLS_PREAMBLE = r"""
import hashlib

import pytest
from PIL import ImageDraw
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from pdf_reme.application.bates.options import BatesOptions
from pdf_reme.application.enhancement.options import ScanEnhancementOptions
from pdf_reme.application.use_cases.number_pdfs import BatesSource
from pdf_reme.infrastructure.pdf.output_publisher import OutputPublisher
from pdf_reme.shared.paths.app_paths import AppPaths

paths = AppPaths()
paths.ensure_directories()


def pdf(name, pages=3, width=300):
    path = files / name
    with pikepdf.new() as document:
        for number in range(pages):
            page = document.add_blank_page(page_size=(width, 400))
            page.obj.Contents = document.make_stream(
                f"0 0 {number + 5} 9 re f".encode()
            )
        document.save(path)
    return str(path)


def scan(name):
    # Metin satırlarına benzeyen, sayfayı kaplayan tek görsel.
    image = Image.new("RGB", (620, 877), (225, 215, 190))
    draw = ImageDraw.Draw(image)
    for row in range(60, 800, 30):
        for column in range(60, 540, 14):
            draw.rectangle((column, row, column + 8, row + 12), fill=(40, 40, 50))
    path = files / name
    image.save(path, "PDF", resolution=75)
    return str(path)


def picture(name, color=(200, 30, 30)):
    path = files / name
    Image.new("RGB", (300, 200), color).save(path)
    return str(path)


def library_files():
    folders = (paths.generated_dir, paths.imported_dir, paths.trash_dir)
    return {
        str(path): hashlib.sha256(path.read_bytes()).hexdigest()
        for folder in folders
        for path in folder.rglob("*")
        if path.is_file()
    }


def reason_of(action):
    with pytest.raises(gw.OperationError) as caught:
        action()
    return caught.value.reason


source = pdf("kaynak.pdf")
other = pdf("öteki.pdf", 2, 500)
locked = gw.encrypt_pdf(source, "hazır", "parola").document.stored_path
number = BatesOptions()
enhancement = ScanEnhancementOptions()


def edit_pdf(name):
    try:
        with gw.open_editing_session(Path(source)) as session:
            session.move_pages(session.order[2:], 0)
            return gw.save_edited_pdf(
                session, name, None, check_cancelled=lambda: None
            )
    except Exception as error:
        raise gw.OperationError(gw.error_reason(error)) from error


TOOLS = {
    "merge": lambda name: gw.merge_pdfs([source, other], name),
    "split_pages": lambda name: gw.split_pdf(
        gw.SplitRequest(source, "pages", name, expression="1")
    ),
    "split_parts": lambda name: gw.split_pdf(
        gw.SplitRequest(source, "parts", name, part_count=3)
    ),
    "compress": lambda name: gw.compress_pdf(IMAGE_PDF, name, BALANCED),
    "encrypt": lambda name: gw.encrypt_pdf(source, name, "parola").document,
    "decrypt": lambda name: gw.decrypt_pdf(locked, name, "parola"),
    "edit": edit_pdf,
    "images_to_pdf": lambda name: gw.convert_files(
        gw.ConvertRequest([PICTURE], name)
    ),
    "pdf_to_images": lambda name: gw.convert_files(
        gw.ConvertRequest([source], name, dpi=72)
    ),
    "enhance": lambda name: gw.enhance_pdf(SCAN, name, enhancement),
    "bates": lambda name: gw.number_pdfs([BatesSource(source, name, 3)], number),
}
IMAGE_PDF = image_pdf("görselli.pdf")
PICTURE = picture("resim.png")
SCAN = scan("tarama.pdf")
"""


def _run(scenario: str, folder: Path) -> None:
    env = dict(os.environ)
    env.update(
        PDFREME_TEST_DATA=str(folder / "pdfreme_test"),
        PDF_REME_DATABASE_URL=(
            f"sqlite:///{(folder / 'pdfreme_test.db').as_posix()}"
        ),
        USERPROFILE=str(folder),
        HOME=str(folder),
        QT_QPA_PLATFORM="offscreen",
        PYTHONIOENCODING="utf-8",
        PYTHONPATH=str(SRC_DIR),
    )

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            PREAMBLE + TOOLS_PREAMBLE + scenario + "\nprint('SCENARIO OK')",
        ],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "SCENARIO OK" in result.stdout


def test_no_tool_overwrites_an_existing_file(tmp_path):
    _run(
        r"""
# Köşeli ayraç dosya aramasında joker karakterdir.
for name in ("rapor", "rapor [1]"):
    for tool, run in TOOLS.items():
        for _ in range(2):
            before = library_files()
            run(name)
            after = library_files()
            assert len(after) > len(before), (tool, name)
            assert before.items() <= after.items(), (tool, name)

for document in gw.fetch_library_documents():
    content = Path(document.stored_path).read_bytes()
    assert hashlib.sha256(content).hexdigest() == document.sha256
""",
        tmp_path,
    )


def test_failed_commit_leaves_no_file_behind(tmp_path):
    _run(
        r"""
kept = gw.merge_pdfs([source, other], "duran")
trashed = gw.merge_pdfs([source, other], "çöpteki")
gw.move_to_trash(trashed.id)
before = library_files()
records = {document.id for document in gw.fetch_library_documents()}


def refuse(session):
    raise OperationalError("COMMIT", {}, Exception("disk I/O error"))


event.listen(Session, "before_commit", refuse)

for tool, run in TOOLS.items():
    assert reason_of(lambda run=run: run("yeni")) == "library_failed", tool
    assert library_files() == before, tool

outcome, = gw.import_documents([source])
assert (outcome.status, outcome.reason) == ("failed", "save_failed")
assert library_files() == before

# Çöp ve geri yükleme: dosya, kaydın gösterdiği yere döner.
assert reason_of(lambda: gw.move_to_trash(kept.id)) == "library_failed"
assert reason_of(lambda: gw.restore_from_trash(trashed.id)) == "library_failed"
assert library_files() == before

event.remove(Session, "before_commit", refuse)
assert {d.id for d in gw.fetch_library_documents()} == records
gw.move_to_trash(kept.id)
gw.restore_from_trash(trashed.id)
restored, = [d for d in gw.fetch_library_documents() if d.id == trashed.id]
assert Path(restored.stored_path).is_file()
""",
        tmp_path,
    )


def test_unwritable_target_is_reported_and_leaves_nothing(tmp_path):
    _run(
        r"""
OutputPublisher._RETRY_DELAYS_SECONDS = (0.0,)
before = library_files()
records = len(gw.fetch_library_documents())
write = OutputPublisher._write_temp


def failing(code):
    # Çok dosya yazan araçta hata ikinci dosyada çıkar.
    written = []

    def write_temp(self, candidate, directory):
        temp = write(self, candidate, directory)
        written.append(temp)
        if len(written) == 1 and MANY:
            return temp
        temp.unlink()
        raise OSError(code, os.strerror(code), str(directory))

    return write_temp


for code, reason in (
    (errno.ENOSPC, "disk_full"),
    (errno.EACCES, "output_locked" if os.name == "nt" else "permission_denied"),
    (errno.EPERM, "permission_denied"),
):
    for tool, run in TOOLS.items():
        MANY = tool in ("split_parts", "pdf_to_images")
        OutputPublisher._write_temp = failing(code)
        assert reason_of(lambda run=run: run("yeni")) == reason, (tool, code)
        assert library_files() == before, (tool, code)

OutputPublisher._write_temp = write
assert len(gw.fetch_library_documents()) == records
assert list(paths.temp_dir.iterdir()) == []

for name in ("a:b", "soru?", "NUL", "../üst", " "):
    for tool, run in TOOLS.items():
        assert reason_of(lambda run=run, name=name: run(name)) == "invalid_name", (
            tool,
            name,
        )
assert library_files() == before
""",
        tmp_path,
    )


def test_sources_stay_untouched_and_long_names_fit(tmp_path):
    _run(
        r"""
sources = [Path(p) for p in (source, other, IMAGE_PDF, PICTURE, SCAN, locked)]
before = [path.read_bytes() for path in sources]

for tool, run in TOOLS.items():
    run("ç" * 240)

assert [path.read_bytes() for path in sources] == before

for document in gw.fetch_library_documents():
    assert len(document.stored_path) < 260
    assert Path(document.stored_path).is_file()

assert reason_of(lambda: gw.toggle_favorite("yok")) == "not_found"
assert reason_of(lambda: gw.set_favorite("yok", True)) == "not_found"
""",
        tmp_path,
    )


def test_page_images_report_real_progress(tmp_path):
    _run(
        r"""
reports = []
documents = gw.convert_files(
    gw.ConvertRequest([source, other], dpi=72),
    lambda percent, text: reports.append((percent, text)),
)
assert len(documents) == 5
assert [percent for percent, _text in reports] == [0, 20, 40, 60, 80, 99, 100]
assert [text for _percent, text in reports[1:6]] == (
    ["kaynak.pdf"] * 3 + ["öteki.pdf"] * 2
)
""",
        tmp_path,
    )
