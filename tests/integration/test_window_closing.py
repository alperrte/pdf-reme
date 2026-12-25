"""Pencere, iptal edilemeyen bir iş sürerken kapatılır.

Ayrı süreçte çalışır: çalışan bir iş parçacığının yok edilmesi süreci çökertir.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"

SCRIPT = """
import sys
import threading
import time
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from pdf_reme import __main__ as entry

application = QApplication([])
entry.load_backend()

from pdf_reme.presentation.pages import convert_page, pdf_tool_page
from pdf_reme.presentation.widgets import task_runner
from pdf_reme.presentation.windows.main_window import MainWindow

key, frees_window = sys.argv[1], sys.argv[2] == "abandoned"

if frees_window:
    convert_page.SHUTDOWN_WAIT_MS = pdf_tool_page.SHUTDOWN_WAIT_MS = 50

release = threading.Event()
finished = []

def job():
    release.wait(20)
    # Pencere yok edildikten sonra da sürsün.
    time.sleep(0.5)
    finished.append(True)

window = MainWindow()
window.show_page(key)
window.show()
page = window._page(key)
reported = []
page._runner.succeeded.connect(reported.append)
page._runner.run(job)

def close():
    shutdown = page.shutdown

    def checked_shutdown():
        assert not window.isVisible()
        shutdown()

    page.shutdown = checked_shutdown
    threading.Timer(0.2, release.set).start()
    window.close()

QTimer.singleShot(0, close)
assert application.exec() == 0
assert bool(finished) != frees_window
del page
window.deleteLater()
del window
application.processEvents()
task_runner.wait_for_abandoned_tasks()
application.processEvents()
assert finished == [True] and reported == []
print("closed")
"""


@pytest.mark.parametrize(
    ("page", "outcome"),
    (("convert", "abandoned"), ("merge", "abandoned"), ("edit", "awaited")),
)
def test_closing_the_window_lets_the_running_job_finish(tmp_path, page, outcome):
    environment = {
        **os.environ,
        "PYTHONPATH": str(SRC),
        "PYTHONUTF8": "1",
        "QT_QPA_PLATFORM": "offscreen",
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "APPDATA": str(tmp_path),
        "LOCALAPPDATA": str(tmp_path),
    }

    result = subprocess.run(
        [sys.executable, "-c", SCRIPT, page, outcome],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "closed"
