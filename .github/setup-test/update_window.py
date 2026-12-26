"""Gerçek pencere + gerçek Setup: update_window.py <setup> <klasör> <ad>.

Kurulum başlamadan biterse uygulama açık kalmalı, başlarsa kapanmalı.
"""
import ctypes
import hashlib
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

setup, folder, name = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
log = (folder / f"{name}.log").open("w", encoding="utf-8")
started = time.monotonic()


def note(text: str) -> None:
    print(f"{time.monotonic() - started:6.1f} sn {text}", file=log, flush=True)


app = QApplication([])
app.setOrganizationName("PDF-REME")
app.setApplicationName("PDF-REME")

import pdf_reme.__main__ as entry
from pdf_reme.presentation import backend_gateway
from pdf_reme.presentation.theme import get_theme_manager
from pdf_reme.presentation.update_checker import UpdatePackage, UpdateResult
from pdf_reme.presentation.windows.main_window import MainWindow

note(f"yönetici: {bool(ctypes.windll.shell32.IsUserAnAdmin())}")
entry.load_fonts()
entry.load_stylesheet(app)
get_theme_manager().apply_palette(app)
backend_gateway.initialize()
window = MainWindow()
window._startup_tasks_scheduled = True
window.show()

package = UpdatePackage(
    setup.name,
    "https://github.com/alperrte/pdf-reme/",
    setup.stat().st_size,
    hashlib.sha256(setup.read_bytes()).hexdigest(),
)
result = UpdateResult(
    "update_available", "1.5.0", package.url, datetime.now(timezone.utc),
    "- **Deneme:** madde", package,
)
flow = window._update_flow
phase = "hazır"


def drive() -> None:
    global phase
    dialog = flow._dialog
    if phase == "hazır" and dialog is not None:
        dialog._on_downloaded(setup)
        dialog._request_install()
        phase = "bekliyor"
        note(f"bekliyor: {dialog._waiting_for_setup}, uyarı: {dialog._launch_message.text()!r}")
    elif phase == "bekliyor" and dialog is not None and not dialog._waiting_for_setup:
        phase = "bitti"
        note(f"kurulum başlamadan bitti; pencere açık: {window.isVisible()}, {dialog._launch_message.text()!r}")
        QTimer.singleShot(4000, lambda: (note("AÇIK KALDI" if window.isVisible() else "KAPANDI"), app.exit(0)))


timer = QTimer()
timer.timeout.connect(drive)
timer.start(200)
QTimer.singleShot(1000, lambda: flow.show_update(result))
QTimer.singleShot(170_000, lambda: (note("ZAMAN AŞIMI"), app.exit(3)))
app.exec()
if phase == "bekliyor" and not window.isVisible():
    note("kurulum başladı; uygulama KAPANDI")
