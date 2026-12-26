"""Setup denemesi için sentetik kütüphane: create | snapshot <json> | first-start <önce> <sonra> | tools.

PYTHONPATH ile verilen sürümün (eski sürüm veya 1.4.0) kaynak kodunu kullanır.
"""
import hashlib
import json
import sqlite3
import sys
import winreg
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

import pikepdf
from PIL import Image, ImageDraw

SETTINGS_KEY = r"Software\PDF-REME\PDF-REME"
DATA = Path.home() / "Documents" / "PDF-REME"


def make_pdf(path: Path, pages: int) -> None:
    image = Image.effect_noise((1600, 1200), 60).convert("RGB")
    ImageDraw.Draw(image).ellipse((200, 200, 1200, 900), fill=(200, 40, 60))
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=95)
    with pikepdf.new() as pdf:
        for number in range(pages):
            page = pdf.add_blank_page(page_size=(400, 300))
            picture = pdf.make_stream(
                buffer.getvalue(), Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image,
                Width=1600, Height=1200, BitsPerComponent=8,
                ColorSpace=pikepdf.Name.DeviceRGB, Filter=pikepdf.Name.DCTDecode,
            )
            page.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(Im0=picture))
            page.Contents = pdf.make_stream(b"q 400 0 0 300 0 0 cm /Im0 Do Q")
        pdf.save(path)


def application():
    from PySide6.QtCore import QCoreApplication

    app = QCoreApplication([])
    app.setApplicationName("PDF-REME")
    app.setOrganizationName("PDF-REME")
    return app


def create() -> None:
    app = application()
    try:
        from pdf_reme.application.compression.options import CompressionProfile
        from pdf_reme.application.compression.presets import get_preset_options

        level = get_preset_options(CompressionProfile.BALANCED)
    except ModuleNotFoundError:  # 1.0.0
        level = "balanced"
    from pdf_reme.infrastructure.database.init_db import init_database
    from pdf_reme.presentation import app_settings
    from pdf_reme.presentation import backend_gateway as gateway

    init_database()
    source = Path.home() / "setup-test-sources"
    source.mkdir()
    paths = []
    for index, name in enumerate(("Türkçe belge ğüşıöç.pdf", "ikinci.pdf", "çöp.pdf"), 1):
        make_pdf(source / name, index)
        paths.append(str(source / name))
    gateway.import_documents(paths)
    documents = {d.display_name: d for d in gateway.fetch_library_documents()}
    assert len(documents) == 3, documents
    gateway.toggle_favorite(documents["Türkçe belge ğüşıöç.pdf"].id)
    gateway.move_to_trash(documents["çöp.pdf"].id)
    gateway.compress_pdf(documents["ikinci.pdf"].stored_path, "eski cikti", level)
    app_settings.set_startup_theme("dark")
    app_settings.set_startup_language("en")
    app_settings.set_default_compress_level("strong")
    app_settings.set_startup_animation(False)
    del app


def snapshot(target: str) -> None:
    files = {
        str(p.relative_to(DATA)): hashlib.sha256(p.read_bytes()).hexdigest()
        for folder in ("library", "trash") for p in sorted((DATA / folder).rglob("*")) if p.is_file()
    }
    with sqlite3.connect(DATA / "database" / "pdf_reme.db") as connection:
        rows = [list(map(str, r)) for r in connection.execute("select * from documents order by id")]
    settings = {}

    def walk(path: str) -> None:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            children, values, _ = winreg.QueryInfoKey(key)
            for i in range(values):
                name, value, _ = winreg.EnumValue(key, i)
                settings[f"{path}\\{name}"] = str(value)
            for i in range(children):
                walk(f"{path}\\{winreg.EnumKey(key, i)}")

    walk(SETTINGS_KEY)
    state = {"files": files, "rows": rows, "settings": settings}
    assert len(rows) == 4 and len(files) >= 4 and len(settings) >= 4, state
    Path(target).write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")
    print(len(files), "dosya", len(rows), "kayıt", len(settings), "ayar")


def first_start(before: str, after: str) -> None:
    """1.4.0'ın ilk açılışı yalnızca çöp kutusu süresinin başlangıcını ekler."""
    old, new = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (before, after))
    started = new["settings"].pop(f"{SETTINGS_KEY}\\trash\\retention_start")
    assert abs(datetime.now() - datetime.fromisoformat(started)) < timedelta(minutes=10), started
    assert old == new, (old, new)
    print("ilk açılış veriyi ve eski ayarları korudu; çöp süresi", started)


def tools() -> None:
    """Güncellenen sürüm, eski kütüphanedeki belgeyi işleyebiliyor mu."""
    app = application()
    from pdf_reme.application.bates.options import BatesFormat, BatesOptions
    from pdf_reme.application.enhancement.options import ScanEnhancementOptions
    from pdf_reme.application.use_cases.number_pdfs import BatesSource
    from pdf_reme.presentation import app_info, app_settings
    from pdf_reme.presentation import backend_gateway as gateway

    assert app_info.APP_VERSION == sys.argv[2]
    assert app_settings.default_compress_level() == "strong"
    assert app_settings.startup_theme() == "dark"
    assert len(gateway.fetch_favorites()) == 1 and len(gateway.fetch_trashed()) == 1
    document = gateway.fetch_favorites()[0]
    before = Path(document.stored_path).read_bytes()
    result = gateway.enhance_pdf(document.stored_path, "tarama cikti", ScanEnhancementOptions())
    assert Path(document.stored_path).read_bytes() == before
    assert len(gateway.fetch_library_documents()) == 4
    print("iyileştirme:", result.outcome)
    numbered = gateway.number_pdfs(
        [BatesSource(document.stored_path, "bates cikti", 1)],
        BatesOptions(format=BatesFormat(prefix="ZETA-")),
    )
    assert not numbered.failed and len(numbered.numbered) == 1, numbered
    assert Path(document.stored_path).read_bytes() == before
    assert len(gateway.fetch_library_documents()) == 5
    with pikepdf.open(numbered.numbered[0].document.stored_path) as pdf:
        assert len(pdf.pages) == 1
    print("bates:", numbered.numbered[0].outcome)
    from pdf_reme.application.compression.options import CompressionProfile
    from pdf_reme.application.compression.presets import get_preset_options

    print("sıkıştırma:", gateway.compress_pdf(
        document.stored_path, "yeni cikti", get_preset_options(CompressionProfile.STRONG)))
    assert Path(document.stored_path).read_bytes() == before
    del app


{"create": create, "snapshot": lambda: snapshot(sys.argv[2]), "tools": tools,
 "first-start": lambda: first_start(*sys.argv[2:4])}[sys.argv[1]]()
